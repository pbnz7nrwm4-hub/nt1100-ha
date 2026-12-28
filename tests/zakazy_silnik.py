"""Zakazy na prawdziwym silniku GraphHopper 10 z naszą konfiguracją (silnik-tras/config.yml) i sztuczną mapą OSM (T13, T16, 28.12).

Poza bramką: potrzebuje Javy 17+ i pliku silnika (46 MB, nie ma go w repozytorium; ten sam plik działa w kontenerze tras):
    NT1100_GH_JAR=/ścieżka/graphhopper-web-10.0.jar python3 tests/zakazy_silnik.py
Trwa ok. pół minuty, niczego poza katalogiem tymczasowym nie zapisuje. Puszczać po zmianie gh_route/ban_area/ban_check albo wersji silnika.

Mapa ma cztery części połączone w jedną sieć:
  - łańcuch 40 łuków: każdy ma krótką drogę po łuku (zakaz stawiamy w jego środku) i dłuższą zapasową;
  - autostrada: dwie jezdnie po łuku ok. 4 km bez zjazdów, obok wolniejsza droga krajowa;
  - siatka ulic 14 x 14 co 250 m;
  - dolina: jedyna droga między miastem a miejscowością."""
import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SILNIK = os.path.join(REPO, "silnik-tras")
sys.path.insert(0, os.path.join(REPO, "nt1100_jazdy"))
import nav  # noqa: E402
import ntt  # noqa: E402

LAT0, LON0 = 50.0, 19.0
KX, KY = 111320.0 * math.cos(math.radians(LAT0)), 111320.0


def ll(x, y):
    """metry (wschód, północ) → (lat, lon)"""
    return LAT0 + y / KY, LON0 + x / KX


def arc(a, b, sag, n=24):
    """Łuk (parabola) z a do b wygięty o sag metrów w lewo od kierunku jazdy."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    d = math.hypot(dx, dy)
    nx, ny = -dy / d, dx / d
    out = []
    for i in range(n + 1):
        t = i / n
        h = 4 * sag * t * (1 - t)
        out.append((a[0] + dx * t + nx * h, a[1] + dy * t + ny * h))
    return out


class Mapa:
    def __init__(self):
        self.nodes, self.ways, self.ids = [], [], {}

    def node(self, p):
        k = (round(p[0], 2), round(p[1], 2))
        if k not in self.ids:
            self.ids[k] = len(self.ids) + 1
            self.nodes.append((self.ids[k],) + ll(*p))
        return self.ids[k]

    def way(self, pts, **tags):
        self.ways.append(([self.node(p) for p in pts], tags))

    def zapisz(self, path):
        with open(path, "w", encoding="utf-8") as f:
            f.write("<?xml version='1.0' encoding='UTF-8'?>\n<osm version='0.6'>\n")
            for i, la, lo in self.nodes:
                f.write("<node id='%d' version='1' lat='%.7f' lon='%.7f'/>\n" % (i, la, lo))
            for k, (nd, tags) in enumerate(self.ways, 1):
                f.write("<way id='%d' version='1'>%s%s</way>\n" % (
                    k, "".join("<nd ref='%d'/>" % n for n in nd), "".join("<tag k='%s' v='%s'/>" % kv for kv in tags.items())))
            f.write("</osm>\n")


LUKI = 40
KROK = 700.0


def zbuduj():
    m = Mapa()
    miejsca = {"luki": [], "start_lukow": (0.0, 0.0)}
    # ---- łańcuch łuków
    for k in range(LUKI):
        a, b = (k * KROK, 0.0), (k * KROK + 500.0, 0.0)
        # różne wygięcia i skręcenie całej pary, żeby prostokąt końców był raz wąski, raz szeroki
        b = (b[0], 60.0 * ((k % 5) - 2))
        sag = 90.0 + 12.0 * (k % 10)
        pts = arc(a, b, sag)
        m.way(pts, highway="secondary", maxspeed="70")
        miejsca["luki"].append(pts[len(pts) // 2])
        m.way([a, (a[0] + 60, -260.0), (b[0] - 60, -260.0), b], highway="tertiary", maxspeed="50")
        nast = ((k + 1) * KROK, 0.0)
        m.way([b, nast], highway="secondary", maxspeed="70")
    koniec = (LUKI * KROK, 0.0)
    miejsca["koniec_lukow"] = koniec
    # ---- autostrada: od końca łańcucha na wschód; jezdnie oddalone o 24 m, łuk 4 km
    w1, e1 = (koniec[0] + 400, 0.0), (koniec[0] + 4400, 0.0)
    na_wsch = arc((w1[0], -12.0), (e1[0], -12.0), 650.0, 60)          # w kierunku wschodnim
    na_zach = [(x, y + 24.0) for x, y in reversed(na_wsch)]
    m.way(na_wsch, highway="motorway", oneway="yes", maxspeed="140", ref="A4")
    m.way(na_zach, highway="motorway", oneway="yes", maxspeed="140", ref="A4")
    m.way([koniec, w1], highway="secondary", maxspeed="90")
    for p, q in ((w1, na_wsch[0]), (na_wsch[-1], e1), (e1, na_zach[0]), (na_zach[-1], w1)):
        m.way([p, q], highway="motorway_link", oneway="yes", maxspeed="60")
    m.way([w1, (w1[0], -900.0), (e1[0], -900.0), e1], highway="primary", maxspeed="70")
    miejsca.update(w1=w1, e1=e1, na_wsch=na_wsch, na_zach=na_zach)
    # ---- siatka ulic
    g0 = (e1[0] + 500, 0.0)
    m.way([e1, g0], highway="secondary", maxspeed="70")
    N, S = 14, 250.0
    for i in range(N):
        m.way([(g0[0] + j * S, i * S) for j in range(N)], highway="tertiary", maxspeed="50")
        m.way([(g0[0] + i * S, j * S) for j in range(N)], highway="tertiary", maxspeed="50")
    miejsca["siatka"] = (g0, N, S)
    # ---- dolina: jedyna droga
    d0 = (g0[0] + (N - 1) * S, 0.0)
    d1 = (d0[0] + 3000, 0.0)
    m.way([d0, d1], highway="secondary", maxspeed="70")
    # miejscowość na końcu doliny (krzyżujące się ulice: silnik zna granice mapy tylko ze skrzyżowań)
    for i in range(4):
        m.way([(d1[0] + j * 200.0, i * 200.0) for j in range(4)], highway="tertiary", maxspeed="50")
        m.way([(d1[0] + i * 200.0, j * 200.0) for j in range(4)], highway="tertiary", maxspeed="50")
    miejsca.update(d0=d0, d1=d1, d2=(d1[0] + 400.0, 400.0))
    return m, miejsca


def _port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Silnik:
    """GraphHopper z konfiguracją z repozytorium (bez wysokości: kafelki SRTM wymagają sieci)."""

    def __init__(self, jar):
        self.dir = tempfile.mkdtemp(prefix="gh-zakazy-")
        self.mapa, self.miejsca = zbuduj()
        osm = os.path.join(self.dir, "mapa.osm")
        self.mapa.zapisz(osm)
        self.port, adm = _port(), _port()
        with open(os.path.join(SILNIK, "config.yml"), encoding="utf-8") as f:
            c = f.read()
        c = re.sub(r"datareader\.file: .*", "datareader.file: " + osm, c)
        c = re.sub(r"graph\.location: .*", "graph.location: " + os.path.join(self.dir, "graf"), c)
        c = re.sub(r"custom_models\.directory: .*", "custom_models.directory: " + SILNIK, c)
        c = re.sub(r"\n  graph\.elevation\.[^\n]*", "", c).replace(", average_slope, max_slope", "")
        c = c.replace("port: 8989", "port: %d" % self.port).replace("port: 8990", "port: %d" % adm).replace("bind_host: 0.0.0.0", "bind_host: 127.0.0.1")
        cfg = os.path.join(self.dir, "config.yml")
        with open(cfg, "w", encoding="utf-8") as f:
            f.write(c)
        self.url = "http://127.0.0.1:%d" % self.port
        self.log = open(os.path.join(self.dir, "log.txt"), "wb")
        self.p = subprocess.Popen(["java", "-Xmx1500m", "-jar", os.path.abspath(jar), "server", cfg], cwd=self.dir,
                                  stdout=self.log, stderr=subprocess.STDOUT)
        for _ in range(240):
            if self.p.poll() is not None:
                raise RuntimeError("silnik nie wystartował:\n" + self.ogon())
            try:
                with urllib.request.urlopen(self.url + "/info", timeout=2) as r:
                    json.loads(r.read())
                return
            except (OSError, ValueError):
                time.sleep(0.5)
        raise RuntimeError("silnik nie odpowiada:\n" + self.ogon())

    def ogon(self):
        with open(os.path.join(self.dir, "log.txt"), encoding="utf-8", errors="replace") as f:
            return f.read()[-3000:]

    def stop(self):
        self.p.terminate()
        try:
            self.p.wait(20)
        except subprocess.TimeoutExpired:
            self.p.kill()
        self.log.close()
        shutil.rmtree(self.dir, ignore_errors=True)


class ZakazyNaSilnikuTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = Silnik(os.environ["NT1100_GH_JAR"])
        cls.addClassCleanup(cls.s.stop)
        cls.m = cls.s.miejsca
        cls.d = tempfile.mkdtemp(prefix="nt1100-zakaz-")
        cls.addClassCleanup(shutil.rmtree, cls.d, True)
        cls.n = nav.Nav(os.path.join(cls.d, "s"), cls.d, lambda: {"engine_url": cls.s.url})

    def trasa(self, a, b, **k):
        return self.n.gh_route([ll(*a), ll(*b)], "szybko", [], **k)

    def dawniej(self, a, b, zakaz):
        """Zapytanie sprzed 28.12: koło 60 m jako Polygon i mnożnik 0."""
        body = {"points": [[p[1], p[0]] for p in (ll(*a), ll(*b))], "profile": "motocykl", "points_encoded": False, "ch.disable": True,
                "custom_model": self.n.gh_custom_model("szybko", [])}
        body["custom_model"]["areas"] = {"type": "FeatureCollection", "features": [{"type": "Feature", "id": "blok0", "properties": {}, "geometry": {
            "type": "Polygon", "coordinates": [nav.circle(*ll(*zakaz), 60)]}}]}
        body["custom_model"]["priority"].insert(0, {"if": "in_blok0", "multiply_by": "0"})
        return self.n.gh_parse(nav.http_json(self.s.url + "/route", body, timeout=30)["paths"][0])

    @staticmethod
    def odl(r, p):
        return min(nav.seg_dist(ll(*p), a, b) for a, b in zip(r["pts"], r["pts"][1:]))

    def ulica(self, i, j):
        g0, _, s = self.m["siatka"]
        return (g0[0] + i * s, j * s)

    def test_1_zakaz_w_srodku_luku(self):
        """T13: 40 łuków o różnym wygięciu; zakaz w środku każdego musi dać drogę zapasową."""
        dawniej = teraz = 0
        for k, p in enumerate(self.m["luki"]):
            a, b = ((k * KROK - 300, 0.0) if k else self.m["start_lukow"]), ((k + 1) * KROK + 100, 0.0)
            self.assertLess(self.odl(self.trasa(a, b), p), 5)              # bez zakazu jedzie łukiem
            dawniej += self.odl(self.dawniej(a, b, p), p) > 50
            r = self.trasa(a, b, blocks=[ll(*p)])
            teraz += self.odl(r, p) > 50 and r["ban_hit"] == 0
        print("łuki ominięte: dawniej %d z 40, teraz %d z 40" % (dawniej, teraz))
        self.assertEqual(teraz, 40)
        self.assertLess(dawniej, 40)                                       # błąd silnika nadal istnieje, więc obejście jest potrzebne

    def test_2_autostrada(self):
        srodek = self.m["na_wsch"][30]
        self.assertLess(self.odl(self.trasa(self.m["w1"], self.m["e1"]), srodek), 5)
        self.assertGreater(self.odl(self.trasa(self.m["w1"], self.m["e1"], blocks=[ll(*srodek)]), srodek), 50)
        # już na autostradzie, zamknięcie dalej przed zjazdem: trasa zostaje na tej samej jezdni i mówi, że zakazu nie ominęła
        s = self.m["na_wsch"][18]
        r = self.trasa(s, self.m["e1"], blocks=[ll(*srodek)])
        self.assertLess(ntt.dist_m(ll(*s), r["pts"][0]), 5)
        self.assertLess(self.odl(r, self.m["na_wsch"][24]), 5)
        self.assertEqual(r["ban_hit"], 1)

    def test_3_zakaz_na_starcie_mecie_i_obok(self):
        """T16: start i meta zostają tam, gdzie są."""
        a, b = self.ulica(1, 1), self.ulica(10, 8)
        for z in (a, b, (a[0] + 20, a[1])):
            r = self.trasa(a, b, blocks=[ll(*z)])
            self.assertLess(max(ntt.dist_m(ll(*a), r["pts"][0]), ntt.dist_m(ll(*b), r["pts"][-1])), 5)
            self.assertEqual(r["ban_hit"], 1)
        # start w szczerym polu na drodze z zakazem: dawniej błąd 400
        s = (self.m["d0"][0] + 1500, 0.0)
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.dawniej(s, self.m["d2"], s)
        self.assertEqual(e.exception.code, 400)
        r = self.trasa(s, self.m["d2"], blocks=[ll(*s)])
        self.assertLess(ntt.dist_m(ll(*s), r["pts"][0]), 5)
        self.assertEqual(r["ban_hit"], 1)

    def test_4_jedyna_droga_to_blad_nie_cicha_trasa(self):
        with self.assertRaises(RuntimeError) as e:
            self.trasa(self.ulica(12, 1), self.m["d2"], blocks=[ll(self.m["d0"][0] + 1500, 0.0)])
        self.assertEqual(str(e.exception), nav.ZAKAZ_BRAK_OBJAZDU)

    def test_5_objazd_odcinka(self):
        a, b = self.ulica(1, 1), self.ulica(10, 8)
        pts = self.trasa(a, b)["pts"]
        om = pts[2:len(pts) // 2]
        r = self.trasa(a, b, avoid_segment=om)
        self.assertLess(ntt.dist_m(ll(*a), r["pts"][0]), 5)
        self.assertEqual(sum(min(nav.seg_dist(p, x, y) for x, y in zip(r["pts"], r["pts"][1:])) < 15 for p in om[1:]), 0)
        s = self.m["na_wsch"][18]                                          # na autostradzie bez zjazdu nie ma objazdu
        jezdnia = self.trasa(s, self.m["e1"])["pts"]
        with self.assertRaises(RuntimeError):
            self.trasa(s, self.m["e1"], avoid_segment=jezdnia[2:-2])

    def test_6_czas_z_32_zakazami(self):
        _, n, _ = self.m["siatka"]
        zak = [ll(*self.ulica((7 * k) % (n - 2) + 1, (5 * k) % (n - 2) + 1)) for k in range(32)]

        def sr(**k):
            t = []
            for _ in range(15):
                t0 = time.time()
                try:
                    self.trasa(self.ulica(1, 0), self.ulica(n - 1, n - 2), **k)
                except RuntimeError as e:
                    self.assertEqual(str(e), nav.ZAKAZ_BRAK_OBJAZDU)
                t.append(time.time() - t0)
            return sorted(t)[7] * 1000
        bez, z = sr(), sr(blocks=zak)
        print("czas trasy: bez zakazów %.0f ms, z 32 zakazami %.0f ms" % (bez, z))
        self.assertLess(z, bez + 100)


if __name__ == "__main__":
    if not os.path.isfile(os.environ.get("NT1100_GH_JAR", "")):
        sys.exit("Podaj plik silnika: NT1100_GH_JAR=/ścieżka/graphhopper-web-10.0.jar")
    unittest.main(verbosity=2)
