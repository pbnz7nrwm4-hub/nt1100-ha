"""Testy etapów danych mapgen 2 (etapy 2–10). Bez sieci do prawdziwych usług: lokalny http.server, atrapy osmium/tippecanoe/SDK
overturemaps na PATH, syntetyczne małe wejścia; style z prawdziwych plików operatora (legacy/apex-style-*.json).
Uruchomienie (z katalogu repozytorium): python3 -m unittest discover -s mapgen/testy -p 'test_etapy*.py' -v"""
import gzip
import hashlib
import http.server
import importlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
from unittest import mock

TU = os.path.dirname(os.path.abspath(__file__))
MAPGEN = os.path.dirname(TU)
OPERATOR = os.path.join(MAPGEN, "operator")
sys.dont_write_bytecode = True
sys.path.insert(0, MAPGEN)

from etapy import _wspolne as W  # noqa: E402
from etapy import osm, overture, poi_snapshot, graf_ir, graf_emisja, dem_wikipedia, kafle, rdzen, ciekawe  # noqa: E402

ETAPY = (osm, overture, poi_snapshot, graf_ir, graf_emisja, dem_wikipedia, kafle, rdzen, ciekawe)
with open(os.path.join(OPERATOR, "graph", "PINS.json")) as _f:
    PINS = json.load(_f)
NAGLOWEK = {"boxes": [[13.990216, 48.986421, 24.161023, 55.228256]], "with_history": False,
            "option": {"generator": "osmium/1.16.0", "osmosis_replication_base_url": "https://download.geofabrik.de/europe/poland/updates",
                       "osmosis_replication_sequence_number": "5001", "osmosis_replication_timestamp": "2026-12-16T21:21:35Z",
                       "pbf_dense_nodes": "true", "sorting": "Type_then_ID", "timestamp": "2026-12-16T21:21:35Z"}}


class FakeCtx:
    """Interfejs ctx z KONTRAKT.md p. 5 (bez silnika). przechwyt(cmd, env, cwd) -> True = polecenie obsłużone w teście."""

    def __init__(self, base, params=None, operator=OPERATOR, przechwyt=None):
        self.base = base
        self.budowa = os.path.join(base, "budowy", "20261217-210000")
        self.praca = os.path.join(self.budowa, "praca")
        self.wejscia_dir = os.path.join(self.budowa, "wejscia")
        self.zasoby = os.path.join(base, "zasoby")
        self.operator = operator
        self.params = params or {}
        self.przechwyt = przechwyt
        self.logi, self.szczegoly, self.polecenia, self.wyniki = [], [], [], {}
        for d in (self.praca, self.wejscia_dir, self.zasoby):
            os.makedirs(d, exist_ok=True)

    def log(self, t):
        self.logi.append(t)

    def szczegol(self, t):
        self.szczegoly.append(t)

    def wynik(self, k):
        return self.wyniki.get(k)

    def sha256(self, pe):
        return W.sha256_pliku(pe)

    def sh(self, cmd, env=None, cwd=None):
        cmd = [os.fspath(c) for c in cmd]
        self.polecenia.append(cmd)
        if self.przechwyt and self.przechwyt(cmd, env, cwd):
            return 0
        r = subprocess.run(cmd, env=env, cwd=cwd, capture_output=True, text=True)
        self.logi.extend((r.stdout + r.stderr).splitlines())
        if r.returncode != 0:
            raise W.blad("polecenie %s: kod %d: %s" % (os.path.basename(cmd[0]), r.returncode, (r.stderr or r.stdout)[-500:]))
        return r.returncode


def shim(katalog, nazwa, tresc):
    os.makedirs(katalog, exist_ok=True)
    pe = os.path.join(katalog, nazwa)
    with open(pe, "w") as f:
        f.write("#!%s\n%s" % (sys.executable, tresc))
    os.chmod(pe, 0o755)
    return pe


ATRAPA_OSMIUM = r'''import json, os, sys
a = sys.argv[1:]
log = os.environ.get("FAKE_OSMIUM_LOG")
if log:
    open(log, "a").write(" ".join(a) + "\n")
if a[:1] == ["--version"]:
    print("osmium version 1.99.0 (atrapa)"); sys.exit(0)
if a[:1] == ["fileinfo"]:
    print(open(os.environ["FAKE_FILEINFO"]).read()); sys.exit(0)
if a[:1] == ["check-refs"]:
    print("There are 8 nodes/ways/relations missing"); sys.exit(int(os.environ.get("FAKE_REFS", "0")))
if a[:1] in (["tags-filter"], ["cat"], ["export"]):
    open(a[a.index("-o") + 1], "w").write("atrapa %s\n" % a[0]); sys.exit(0)
sys.exit(3)
'''


class Baza(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mapgen-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = os.path.join(self.tmp, "atrapy")
        shim(self.bin, "osmium", ATRAPA_OSMIUM)
        shim(self.bin, "tippecanoe", "import sys; sys.exit(0)\n")
        shim(self.bin, "tile-join", "import sys; sys.exit(0)\n")
        self.fileinfo = os.path.join(self.tmp, "fileinfo.json")
        self.ustaw_naglowek(NAGLOWEK)
        env = {"PATH": self.bin + os.pathsep + os.environ.get("PATH", ""), "FAKE_FILEINFO": self.fileinfo,
               "no_proxy": "127.0.0.1,localhost", "NO_PROXY": "127.0.0.1,localhost"}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        for k in ("APEX_OSMIUM_REAL", "APEX_PBF_ROOT"):
            os.environ.pop(k, None)
        self.base = os.path.join(self.tmp, "base")
        os.makedirs(self.base)

    def ustaw_naglowek(self, h):
        with open(self.fileinfo, "w") as f:
            json.dump({"file": {"name": "x.pbf"}, "header": h}, f)

    def ctx(self, **kw):
        return FakeCtx(self.base, **kw)

    def dane_osm(self, ctx, naglowek=NAGLOWEK, release=None):
        """Syntetyczny PBF w zasobach + build-inputs.json jak po etapie osm (i opcjonalnie overture)."""
        kat = os.path.join(ctx.zasoby, "osm")
        os.makedirs(kat, exist_ok=True)
        dane = b"PBF-atrapa" * 1000
        sha = hashlib.sha256(dane).hexdigest()
        pbf = os.path.join(kat, "poland-%s.osm.pbf" % sha[:16])
        with open(pbf, "wb") as f:
            f.write(dane)
        s = osm.zbuduj_build_inputs(pbf, {"header": naglowek}, {"bytes": len(dane), "sha256": sha, "md5": hashlib.md5(dane).hexdigest()},
                                    osm.URL_DOMYSLNY, PINS)
        if release:
            s["overture_release"] = release
        W.zapisz_json(W.p(ctx, "build-inputs.json"), s)
        W.zapisz_przebieg(ctx, "osm")
        return s


# ---------------------------------------------------------------- serwer HTTP z Range
class Serwer(http.server.ThreadingHTTPServer):
    daemon_threads = True


class Obsluga(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        s = self.server
        s.zapytania.append((self.path, self.headers.get("Range"), self.headers.get("If-Range")))
        if s.bledy_503 > 0:
            s.bledy_503 -= 1
            self.send_response(503)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path.endswith(".md5"):
            body = (s.md5 + "  poland-latest.osm.pbf\n").encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.endswith("/brak.pbf"):
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        dane = s.dane
        rng, ifr = self.headers.get("Range"), self.headers.get("If-Range")
        if rng and (ifr is None or ifr == s.etag):
            start = int(rng[6:-1])
            if start >= len(dane):
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % len(dane))
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = dane[start:]
            self.send_response(206)
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, len(dane) - 1, len(dane)))
        else:
            body = dane
            self.send_response(200)
        self.send_header("ETag", s.etag)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if s.urwij:
            self.wfile.write(body[:s.urwij])
            self.wfile.flush()
            s.urwij = 0
            self.close_connection = True
            self.connection.shutdown(2)
            return
        self.wfile.write(body)


class TestPobieranie(Baza):
    def setUp(self):
        super().setUp()
        self.srv = Serwer(("127.0.0.1", 0), Obsluga)
        self.srv.zapytania, self.srv.bledy_503, self.srv.urwij, self.srv.etag = [], 0, 0, '"v1"'
        self.ustaw_dane(os.urandom(300000))
        t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.url = "http://127.0.0.1:%d/europe/poland-latest.osm.pbf" % self.srv.server_address[1]

    def ustaw_dane(self, d):
        self.srv.dane = d
        self.srv.md5 = hashlib.md5(d).hexdigest()

    def test_wznawianie_po_zerwaniu(self):
        self.srv.urwij = 100000
        cel = os.path.join(self.tmp, "x.pbf")
        w = W.pobierz_plik(self.url, cel, md5=self.srv.md5, log=lambda t: None, spij=lambda s: None)
        self.assertEqual(w["sha256"], hashlib.sha256(self.srv.dane).hexdigest())
        self.assertTrue(w["wznowiono"])
        self.assertEqual(self.srv.zapytania[-1][1], "bytes=100000-")
        self.assertEqual(self.srv.zapytania[-1][2], '"v1"')
        self.assertFalse(os.path.exists(cel + ".part"))

    def test_zmieniony_plik_od_zera(self):
        self.srv.urwij = 50000
        cel = os.path.join(self.tmp, "x.pbf")
        with self.assertRaises(W.BladPobierania):
            W.pobierz_plik(self.url, cel, proby=1, log=lambda t: None, spij=lambda s: None)
        self.assertEqual(os.path.getsize(cel + ".part"), 50000)
        self.ustaw_dane(os.urandom(200000))
        self.srv.etag = '"v2"'
        w = W.pobierz_plik(self.url, cel, md5=self.srv.md5, log=lambda t: None, spij=lambda s: None)
        self.assertFalse(w["wznowiono"])
        self.assertEqual(w["bytes"], 200000)

    def test_md5_niezgodne(self):
        cel = os.path.join(self.tmp, "x.pbf")
        with self.assertRaisesRegex(W.BladPobierania, "md5"):
            W.pobierz_plik(self.url, cel, md5="0" * 32, log=lambda t: None, spij=lambda s: None)
        self.assertFalse(os.path.exists(cel) or os.path.exists(cel + ".part"))

    def test_ponawianie_503(self):
        self.srv.bledy_503 = 2
        przerwy = []
        w = W.pobierz_plik(self.url, os.path.join(self.tmp, "x.pbf"), md5=self.srv.md5, log=lambda t: None, spij=przerwy.append)
        self.assertEqual(len(przerwy), 2)
        self.assertEqual(w["bytes"], 300000)
        self.srv.bledy_503 = 1
        self.assertIn("poland-latest", W.pobierz_tekst(self.url + ".md5", spij=lambda s: None, log=lambda t: None))

    def test_404_bez_ponawiania(self):
        with self.assertRaisesRegex(W.BladPobierania, "404"):
            W.pobierz_plik(self.url.replace("poland-latest.osm.pbf", "brak.pbf"), os.path.join(self.tmp, "y.pbf"),
                           log=lambda t: None, spij=lambda s: self.fail("nie ponawiać 404"))

    def test_etap_osm_pobranie_i_pamiec(self):
        c = self.ctx(params={"osm_url": self.url})
        self.srv.urwij = 120000
        w = osm.wykonaj(c)
        self.assertTrue(w["pobrano"])
        s = W.czytaj_json(W.p(c, "build-inputs.json"))
        self.assertEqual(s["poland"]["sha256"], hashlib.sha256(self.srv.dane).hexdigest())
        self.assertEqual(s["poland"]["md5"], self.srv.md5)
        self.assertEqual(s["osm_release"], "geofabrik-2026-12-16T21:21:35+00:00")
        self.assertEqual(s["snapshot_date"], "2026-12-16")
        self.assertEqual(s["coverage"], PINS["coverage"])
        self.assertTrue(s["pbf_path"].startswith(os.path.join(c.zasoby, "osm") + os.sep))
        self.assertTrue(os.path.isfile(s["pbf_path"] + ".json"))
        self.assertIsNone(s["overture_release"])
        # pełna kontrola operatora po uzupełnieniu wydania Overture (jak w etapie overture)
        s["overture_release"] = "2026-12-10.0"
        W.zapisz_json(W.p(c, "build-inputs.json"), s)
        self.assertEqual(W.read_spec_operatora(c, W.p(c, "build-inputs.json"))["poland"]["sha256"], s["poland"]["sha256"])
        # drugi przebieg: ten sam .md5 -> bez pobierania
        n = len(self.srv.zapytania)
        w2 = osm.wykonaj(c)
        self.assertFalse(w2["pobrano"])
        self.assertEqual([z[0] for z in self.srv.zapytania[n:]], ["/europe/poland-latest.osm.pbf.md5"])
        self.assertEqual(w2["sha256"], w["sha256"])


# ---------------------------------------------------------------- build-inputs i okno czasu
class TestBuildInputs(Baza):
    def test_walidacja(self):
        c = self.ctx()
        s = self.dane_osm(c)
        kat = os.path.join(c.zasoby, "osm")
        osm.sprawdz_build_inputs(s, PINS, kat)
        zly = dict(s, pbf_path=os.path.join(kat, "z spacja.osm.pbf"))
        with self.assertRaisesRegex(Exception, "niedozwolone znaki"):
            osm.sprawdz_build_inputs(zly, PINS, kat, plik=False)
        with self.assertRaisesRegex(Exception, "poza"):
            osm.sprawdz_build_inputs(dict(s, pbf_path="/var/tmp/inny/poland.osm.pbf"), PINS, kat, plik=False)
        with self.assertRaisesRegex(Exception, "zamrożone"):
            osm.sprawdz_build_inputs(dict(s, coverage=[0, 1]), PINS, kat, plik=False)
        h = json.loads(json.dumps(NAGLOWEK))
        h["option"].pop("osmosis_replication_timestamp")
        with self.assertRaisesRegex(Exception, "osmosis_replication_timestamp"):
            osm.zbuduj_build_inputs("/x.pbf", {"header": h}, {"bytes": 1, "sha256": "a" * 64, "md5": "b" * 32}, "u", PINS)

    def test_read_spec_operatora_tylko_z_zasobow(self):
        c = self.ctx()
        s = self.dane_osm(c, release="2026-12-10.0")
        W.read_spec_operatora(c, W.p(c, "build-inputs.json"))
        # ten sam plik bez APEX_PBF_ROOT: oryginalna reguła operatora (tylko /var/tmp, /mnt) odrzuca ścieżkę
        m = W.wczytaj_build_inputs_operatora(c)
        with self.assertRaisesRegex(ValueError, "unsafe PBF path"):
            m.read_spec(W.p(c, "build-inputs.json"))
        with mock.patch.dict(os.environ, {"APEX_PBF_ROOT": os.path.join(self.tmp, "inny")}):
            with self.assertRaisesRegex(ValueError, "unsafe PBF path"):
                m.read_spec(W.p(c, "build-inputs.json"))
        self.assertTrue(s["pbf_path"].endswith(".osm.pbf"))

    def test_okno_czasu(self):
        s = {"snapshot_date": "2026-12-16"}
        self.assertGreater(W.sprawdz_okno_czasu(s, PINS)["dni_do_konca"], 300)
        for d in ("2027-12-07", "2026-12-06", "2028-01-01"):
            with self.assertRaisesRegex(Exception, "poza zamrożonym oknem czasu"):
                W.sprawdz_okno_czasu({"snapshot_date": d}, PINS)


# ---------------------------------------------------------------- tożsamość wejść
class TestWejscia(Baza):
    def test_kazdy_etap_ma_interfejs(self):
        c = self.ctx()
        for e in ETAPY:
            self.assertIsInstance(e.NAZWA, str)
            self.assertIsInstance(e.OCZEKIWANE_S, int)
            w = e.wejscia(c)
            self.assertIsInstance(w, dict)
            self.assertTrue(all(isinstance(k, str) and isinstance(v, str) for k, v in w.items()), e.__name__)
            self.assertEqual(w, e.wejscia(c), e.__name__)

    def test_zmiany_wejsc(self):
        c = self.ctx()
        a = osm.wejscia(c)
        c.params["osm_url"] = "https://example.invalid/x.osm.pbf"
        self.assertNotEqual(a, osm.wejscia(c))
        self.dane_osm(c)
        r1 = rdzen.wejscia(c)
        W.zapisz_przebieg(c, "kafle")
        r2 = rdzen.wejscia(c)
        self.assertNotEqual(r1, r2)
        self.assertEqual(r2, rdzen.wejscia(c))
        o1 = overture.wejscia(c)
        c.params["overture_release"] = "2026-11-18.0"
        self.assertNotEqual(o1, overture.wejscia(c))
        # overture dopisuje overture_release do build-inputs.json: to zmienia wejścia etapów dalszych, nie samego osm
        a2 = osm.wejscia(c)
        s = W.czytaj_json(W.p(c, "build-inputs.json"))
        s["overture_release"] = "2026-11-18.0"
        W.zapisz_json(W.p(c, "build-inputs.json"), s)
        self.assertEqual(a2, osm.wejscia(c))
        self.assertEqual(o1 != overture.wejscia(c), True)
        c.params.pop("overture_release")
        self.assertEqual(o1, overture.wejscia(c), "etap overture nie zmienia własnej tożsamości, dopisując overture_release")

    def test_suma_z_pamiecia(self):
        c = self.ctx()
        pe = W.p(c, "duzy.bin")
        with open(pe, "wb") as f:
            f.write(b"x" * 1000)
        h = W.suma(c, pe)
        self.assertEqual(h, hashlib.sha256(b"x" * 1000).hexdigest())
        with open(pe, "ab") as f:
            f.write(b"y")
        self.assertNotEqual(W.suma(c, pe), h)
        self.assertEqual(W.suma(c, W.p(c, "nie-ma")), "brak")


# ---------------------------------------------------------------- bin/ i sprzątanie
class TestBin(Baza):
    def kopia_operatora(self):
        op = os.path.join(self.tmp, "operator")
        shutil.copytree(OPERATOR, op, ignore=shutil.ignore_patterns("__pycache__"))
        return op

    def test_sklad_bin(self):
        c = self.ctx()
        b = W.przygotuj_bin(c)
        with open(os.path.join(b, "apex-prep-vector.py")) as f:
            t = f.read()
        self.assertIn("parking_znaczacy", t)
        self.assertIn("APEX_POI_SNAPSHOT", t)
        with open(os.path.join(b, "poi_engine.py"), "rb") as a, open(os.path.join(OPERATOR, "legacy-durable", "poi_engine.py"), "rb") as d:
            self.assertEqual(a.read(), d.read())
        with open(os.path.join(b, "osmium"), "rb") as a, open(os.path.join(OPERATOR, "legacy-durable", "osmium-disk-wrapper"), "rb") as d:
            self.assertEqual(a.read(), d.read())
        self.assertTrue(os.access(os.path.join(b, "osmium"), os.X_OK))
        for n in ("apex-build-prg.sh", "beta_styles.py", "rc_overture.py", "miejsca.py", "dem.py", "build_map.py", "cellstore.py"):
            self.assertTrue(os.path.isfile(os.path.join(b, n)), n)
        self.assertFalse(os.path.exists(os.path.join(b, "apex-prep-vector.py.bak")))
        self.assertTrue(os.path.isfile(W.p(c, "evidence", "cartography-code.sha256")))
        m1 = os.stat(os.path.join(b, ".mapgen-bin.json")).st_mtime_ns
        W.przygotuj_bin(c)
        self.assertEqual(m1, os.stat(os.path.join(b, ".mapgen-bin.json")).st_mtime_ns, "drugi raz bez przebudowy")
        with open(os.path.join(b, "miejsca.py"), "a") as f:
            f.write("# zmiana\n")
        W.przygotuj_bin(c)
        with open(os.path.join(b, "miejsca.py"), "rb") as a, open(os.path.join(OPERATOR, "bin-pomocnicze", "miejsca.py"), "rb") as d:
            self.assertEqual(a.read(), d.read(), "zmieniony plik w bin/ = przebudowa")
        # pliki w operatorze nie dostały bajtkodu
        self.assertEqual([x for x in os.listdir(OPERATOR) if x == "__pycache__"], [])

    def test_piny_pomocnikow(self):
        pp = W.czytaj_json(os.path.join(OPERATOR, "bin-pomocnicze", "PINY.json"))
        for n, h in pp["helper_git_blob_sha1"].items():
            with open(os.path.join(OPERATOR, "bin-pomocnicze", n), "rb") as f:
                self.assertEqual(W.git_blob_sha1(f.read()), h, n)

    def test_zmieniony_pomocnik_odrzucony(self):
        op = self.kopia_operatora()
        with open(os.path.join(op, "bin-pomocnicze", "dem.py"), "a") as f:
            f.write("\n# obca zmiana\n")
        c = self.ctx(operator=op)
        with self.assertRaisesRegex(Exception, "dem.py różni się od przypiętej wersji"):
            W.przygotuj_bin(c)
        self.assertFalse(os.path.exists(W.p(c, "bin")))

    def test_sha256sums_operatora(self):
        sumy = {}
        with open(os.path.join(OPERATOR, "SHA256SUMS")) as f:
            for l in f:
                h, n = l.rstrip("\n").split("  ", 1)
                sumy[n] = h
        teraz = W.sumy_drzewa(OPERATOR)
        teraz.pop("SHA256SUMS")
        self.assertEqual(sumy, teraz)
        self.assertNotIn("prg/prg-lines.geojsonseq.gz", teraz)
        self.assertFalse(any(n.startswith("evidence/") or n == "BUILD-CT100.sh" for n in teraz))

    def test_usun_tylko_w_pracy(self):
        c = self.ctx()
        poza = os.path.join(self.tmp, "poza.txt")
        open(poza, "w").close()
        with self.assertRaisesRegex(Exception, "odmowa"):
            W.usun(c, poza)
        with self.assertRaisesRegex(Exception, "odmowa"):
            W.usun(c, c.praca)
        os.symlink(self.tmp, W.p(c, "dowiazanie"))
        W.usun(c, W.p(c, "dowiazanie"))
        self.assertTrue(os.path.isfile(poza))
        z = os.path.join(c.zasoby, "osm")
        os.makedirs(z)
        open(os.path.join(z, "a.osm.pbf"), "w").close()
        with self.assertRaisesRegex(Exception, "tylko \\*.part"):
            W.usun_part(c, os.path.join(z, "a.osm.pbf"))
        open(os.path.join(z, "a.osm.pbf.part"), "w").close()
        W.usun_part(c, os.path.join(z, "a.osm.pbf.part"))

    def test_sprzatanie_emisji(self):
        c = self.ctx()
        os.makedirs(W.p(c, "graph-emission", "offline-reference"))
        os.makedirs(W.p(c, "scratch", "emisja"))
        W.zapisz_przebieg(c, "graf_emisja")
        # bez IR etap niczego nie kasuje (gotowa emisja zostaje)
        with self.assertRaisesRegex(Exception, "ir-manifest"):
            graf_emisja.wykonaj(c)
        self.assertTrue(os.path.exists(W.p(c, "graph-emission", "offline-reference")))
        self.assertNotEqual(W.przebieg(c, "graf_emisja"), "brak")
        # z IR: niedokończona emisja z poprzedniej próby jest sprzątana na starcie (dalej etap pada, bo nie ma build-inputs.json)
        os.makedirs(W.p(c, "ir"))
        with open(W.p(c, "ir", "ir-manifest.json"), "w") as f:
            f.write("{}")
        with self.assertRaisesRegex(Exception, "build-inputs"):
            graf_emisja.wykonaj(c)
        self.assertFalse(os.path.exists(W.p(c, "graph-emission")))
        self.assertFalse(os.path.exists(W.p(c, "scratch", "emisja")))
        self.assertEqual(W.przebieg(c, "graf_emisja"), "brak")

    def test_wejscia_etapow_nie_zmieniaja_sie_po_skladaniu(self):
        """Regresja: assemble.py (etap 11) przenosi ir/*.json do evidence/NATIONAL-* i pliki grafu do offline-map/. Tożsamość wejść
        etapów 2–10 nie może od tego zależeć, inaczej „Wznów” po błędzie etapu 11/12 uruchamia etap 6 od nowa (kasuje graph-emission
        i pada na braku IR) i zostaje tylko budowa od zera."""
        c = self.ctx()
        self.dane_osm(c, release="2026-11-18.0")
        for n in ("ir/ir-manifest.json", "ir/pre-generation-gate.json", "graph-emission/offline-reference/graph/core/g_1.ntg2",
                  "offline-map/map.pmtiles", "offline-map/core/manifest.json", "poi-snapshot.json", "miejsca.json"):
            os.makedirs(os.path.dirname(W.p(c, n)), exist_ok=True)
            with open(W.p(c, n), "w") as f:
                f.write("{}")
        for k in ("overture", "poi_snapshot", "dem_wikipedia", "kafle", "rdzen", "ciekawe"):
            W.zapisz_przebieg(c, k)
        W.zapisz_przebieg(c, "graf_ir", ir_manifest_sha256=W.sha256_pliku(W.p(c, "ir", "ir-manifest.json")))
        W.zapisz_przebieg(c, "graf_emisja")
        przed = {e.__name__: e.wejscia(c) for e in ETAPY}
        self.assertNotIn("brak", przed["etapy.graf_emisja"]["ir_manifest"])
        # to, co robi assemble.py
        os.makedirs(W.p(c, "evidence"), exist_ok=True)
        for n in ("ir-manifest.json", "pre-generation-gate.json"):
            os.replace(W.p(c, "ir", n), W.p(c, "evidence", "NATIONAL-" + n))
        os.replace(W.p(c, "graph-emission", "offline-reference", "graph", "core", "g_1.ntg2"), W.p(c, "offline-map", "core", "g_1.ntg2"))
        with open(W.p(c, "offline-map", "core", "manifest.json"), "w") as f:
            f.write('{"po": "assemble"}')
        po = {e.__name__: e.wejscia(c) for e in ETAPY}
        self.assertEqual(przed, po)
        # a ponowna emisja w złożonym katalogu to jasna odmowa bez kasowania czegokolwiek
        with self.assertRaisesRegex(Exception, "przeniesiony do dowodów.*od zera"):
            graf_emisja.wykonaj(c)
        self.assertTrue(os.path.isdir(W.p(c, "graph-emission")))

    def test_klonuj(self):
        src = os.path.join(self.tmp, "src")
        os.makedirs(os.path.join(src, "10", "5"))
        with open(os.path.join(src, "10", "5", "1.png"), "w") as f:
            f.write("x")
        W.klonuj(src, os.path.join(self.tmp, "dst"))
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, "dst", "10", "5", "1.png")))
        with self.assertRaises(Exception):
            W.klonuj(src, os.path.join(self.tmp, "dst"))


# ---------------------------------------------------------------- graf IR (atrapy osmium i kompilatora)
class TestGrafIR(Baza):
    def przygotuj(self, gate, refs=0, naglowek=NAGLOWEK):
        c = self.ctx()
        s = self.dane_osm(c, naglowek=naglowek, release="2026-12-10.0")
        W.zapisz_json(W.p(c, "routing-source.json"), overture.zbuduj_source(s, {"release": "2026-12-10.0", "sha256": "c" * 64}))
        W.zapisz_przebieg(c, "overture")
        os.environ["FAKE_REFS"] = str(refs)
        self.kompilacje = []

        def przechwyt(cmd, env, cwd):
            if any(x.endswith("compile_disk.py") for x in cmd):
                self.kompilacje.append(cmd)
                out = cmd[cmd.index("--out") + 1]
                os.makedirs(out)
                W.zapisz_json(os.path.join(out, "pre-generation-gate.json"), gate)
                W.zapisz_json(os.path.join(out, "ir-manifest.json"), {"files": {}})
                self.assertEqual(cmd[cmd.index("--start") + 1], str(PINS["coverage"][0]))
                self.assertEqual(cmd[cmd.index("--end") + 1], str(PINS["coverage"][1]))
                self.assertEqual(env["APEX_SQLITE_CACHE_MIB"], "12288")
                return True
            return False
        c.przechwyt = przechwyt
        return c

    PASS = {"status": "PASS", "compiler_blockers": 0, "source_missing_members": 0, "source_missing_members_ignored": 0,
            "warning_policy": {"id": "GATE-WARN-20261214"}, "accepted_warnings": {"WARN_RELATION_IGNORED": 5}, "edges": 10}

    def test_pass(self):
        c = self.przygotuj(self.PASS)
        w = graf_ir.wykonaj(c)
        self.assertEqual(w["check_refs"], 0)
        self.assertEqual(len(self.kompilacje), 1)
        self.assertTrue(os.path.isfile(W.p(c, "evidence", "routing-input.sha256")))
        self.assertFalse(os.path.exists(W.p(c, "routing-poland.osm")))
        self.assertNotEqual(W.przebieg(c, "graf_ir"), "brak")
        # bin/osmium (osmium-disk-wrapper) przekazał wywołania do atrapy
        self.assertTrue(any(x[:2] == ["osmium", "tags-filter"] for x in c.polecenia) or
                        any("tags-filter" in x for x in c.polecenia))

    def test_bramka_blokady(self):
        g = {"status": "NO_GO_PRE_GENERATION", "compiler_blockers": 7, "source_missing_members": 0,
             "blocker_breakdown": {"BLOCK_464_SOURCE_IDENTITY": 4, "BLOCK_OTHER": 3}}
        c = self.przygotuj(g)
        with self.assertRaisesRegex(Exception, "BLOCK_464_SOURCE_IDENTITY 4, BLOCK_OTHER 3"):
            graf_ir.wykonaj(c)
        self.assertEqual(W.przebieg(c, "graf_ir"), "brak")

    def test_r41_przyjete(self):
        g = dict(self.PASS, source_missing_members_ignored=8)
        c = self.przygotuj(g, refs=1)
        w = graf_ir.wykonaj(c)
        self.assertIn("R4.1", w["check_refs_opis"])
        self.assertTrue(os.path.isfile(W.p(c, "evidence", "refcheck-warning-gate.json")))

    def test_r41_bez_rozliczenia(self):
        c = self.przygotuj(self.PASS, refs=1)
        with self.assertRaisesRegex(Exception, "R4.1"):
            graf_ir.wykonaj(c)

    def test_check_refs_blad_wykonania(self):
        c = self.przygotuj(self.PASS, refs=2)
        with self.assertRaisesRegex(Exception, "kod 2"):
            graf_ir.wykonaj(c)
        self.assertEqual(self.kompilacje, [])

    def test_poza_oknem_czasu(self):
        h = json.loads(json.dumps(NAGLOWEK))
        h["option"]["osmosis_replication_timestamp"] = "2027-12-20T21:00:00Z"
        c = self.przygotuj(self.PASS, naglowek=h)
        log = os.path.join(self.tmp, "osmium.log")
        os.environ["FAKE_OSMIUM_LOG"] = log
        with self.assertRaisesRegex(Exception, "poza zamrożonym oknem czasu"):
            graf_ir.wykonaj(c)
        self.assertFalse(os.path.exists(log), "osmium nie powinien być uruchomiony")

    def test_inny_naglowek(self):
        c = self.przygotuj(self.PASS)
        h = json.loads(json.dumps(NAGLOWEK))
        h["option"]["osmosis_replication_sequence_number"] = "1"
        self.ustaw_naglowek(h)
        with self.assertRaisesRegex(Exception, "nagłówek PBF"):
            graf_ir.wykonaj(c)


# ---------------------------------------------------------------- Overture (atrapa SDK)
FAKE_SDK = {
    "overturemaps/__init__.py": "from .core import record_batch_reader\n",
    "overturemaps/core.py": '''import json
class _R:
    schema = "schemat"
    def __iter__(self):
        for i in range(3):
            yield {"type": "Feature", "id": "ov%d" % i, "geometry": {"type": "Point", "coordinates": [19.0 + i / 10, 52.0]},
                   "properties": {"names": {"primary": "Miejsce %d" % i}}}
def record_batch_reader(kind, bbox=None, release=None):
    assert kind == "place" and release
    return _R()
def get_latest_release():
    return "2026-12-10.0"
''',
    "overturemaps/writers.py": '''import json
class _W:
    def __init__(self, path): self.f = open(path, "w")
    def __enter__(self): return self
    def __exit__(self, *a): self.f.close()
def get_writer(fmt, path, schema=None):
    assert fmt == "geojsonseq"
    return _W(path)
def copy(reader, writer):
    for r in reader: writer.f.write(json.dumps(r) + "\\n")
''',
    "overturemaps-0.0.1.dist-info/METADATA": "Metadata-Version: 2.1\nName: overturemaps\nVersion: 0.0.1\n",
}


class TestOverture(Baza):
    def sdk(self):
        site = os.path.join(self.tmp, "sdk")
        for n, t in FAKE_SDK.items():
            os.makedirs(os.path.dirname(os.path.join(site, n)), exist_ok=True)
            with open(os.path.join(site, n), "w") as f:
                f.write(t)
        pe = os.path.join(self.tmp, "ovpython")
        with open(pe, "w") as f:
            f.write('#!/bin/sh\nPYTHONPATH="%s" exec "%s" -B "$@"\n' % (site, sys.executable))
        os.chmod(pe, 0o755)
        return pe

    def test_brak_sdk(self):
        c = self.ctx(params={"overture_python": sys.executable})
        self.dane_osm(c)
        with self.assertRaisesRegex(Exception, r"Brak SDK overturemaps.*Pythona 3\.11.*pip install overturemaps"):
            overture.wykonaj(c)

    def test_pobranie_pamiec_i_source(self):
        c = self.ctx(params={"overture_python": self.sdk()})
        s = self.dane_osm(c)
        w = overture.wykonaj(c)
        self.assertEqual(w["release"], "2026-12-10.0")
        self.assertFalse(w["z_pamieci"])
        self.assertIn("get_latest_release", w["release_zrodlo"])
        kat = os.path.join(c.zasoby, "overture", "2026-12-10.0", overture.klucz_bbox(PINS["overture_bbox"]))
        self.assertTrue(os.path.isfile(os.path.join(kat, "overture-poland.json")))
        src = W.czytaj_json(W.p(c, "source.json"))
        self.assertEqual(src["pbf_sha256"], s["poland"]["sha256"])
        self.assertEqual(src["overture_release"], "2026-12-10.0")
        rs = W.czytaj_json(W.p(c, "routing-source.json"))
        self.assertNotIn("overture_release", rs)
        self.assertEqual(W.czytaj_json(W.p(c, "build-inputs.json"))["overture_release"], "2026-12-10.0")
        self.assertEqual(W.czytaj_json(W.p(c, "evidence", "BUILD-INPUTS.json")), W.czytaj_json(W.p(c, "build-inputs.json")))
        self.assertEqual(W.czytaj_json(W.p(c, "evidence", "COUNTRY-PINS.json")), PINS)
        w2 = overture.wykonaj(c)
        self.assertTrue(w2["z_pamieci"])
        self.assertEqual(w2["sha256"], w["sha256"])
        # zepsuty wpis pamięci: odłożony, pobrany od nowa
        with open(os.path.join(kat, "overture-poland.geojsonseq"), "a") as f:
            f.write("zmiana\n")
        w3 = overture.wykonaj(c)
        self.assertFalse(w3["z_pamieci"])
        self.assertTrue(any(".niezgodny-" in n for n in os.listdir(os.path.dirname(kat))))

    def test_wydanie_z_params(self):
        c = self.ctx(params={"overture_python": self.sdk(), "overture_release": "2026-11-18.0"})
        self.dane_osm(c)
        self.assertEqual(overture.wykonaj(c)["release"], "2026-11-18.0")
        c.params["overture_release"] = "zle"
        with self.assertRaisesRegex(Exception, "nieprawidłowe wydanie"):
            overture.wykonaj(c)


# ---------------------------------------------------------------- styl 1.0.5 i kafle
def style_beta(katalog):
    os.makedirs(katalog, exist_ok=True)
    for v in kafle.WARIANTY:
        subprocess.run([sys.executable, "-B", os.path.join(OPERATOR, "legacy", "beta_styles.py"),
                        os.path.join(OPERATOR, "legacy", "apex-style-%s.json" % v), os.path.join(katalog, "style-%s.json" % v), v], check=True)
    shutil.copyfile(os.path.join(katalog, "style-moto-day.json"), os.path.join(katalog, "style.json"))


class TestStyl(Baza):
    def test_styl_105_na_prawdziwych_stylach(self):
        k = os.path.join(self.tmp, "om")
        style_beta(k)
        subprocess.run([sys.executable, "-B", os.path.join(OPERATOR, "prepare_styles.py"), k], check=True)
        raport = kafle.styl_105(k, OPERATOR)
        with open(os.path.join(k, "sprite.json")) as f:
            nazwy = set(json.load(f))
        self.assertTrue({"shield-red", "shield-yellow", "shield-green", "sign-d18"} <= nazwy)
        for v in kafle.WARIANTY:
            d = W.czytaj_json(os.path.join(k, "style-%s.json" % v))
            L = {l["id"]: l for l in d["layers"]}
            self.assertEqual(L["road-ref-motorway"]["layout"]["icon-image"][:2], ["concat", "shield-"])
            self.assertEqual(L["dod-gruntowe"]["layout"]["visibility"], "none")
            self.assertNotIn("give_way", json.dumps(L["dod-znaki-ikona"]["filter"]))
            self.assertEqual(L["dod-znaki-ikona"]["layout"]["icon-size"][4], round(0.65 * kafle.ICON_SCALE, 3))
            self.assertEqual(L["road-names"]["layout"]["text-size"], round(18 * kafle.LABEL_SCALE, 3))
            self.assertEqual(L["road-names"]["paint"]["text-halo-width"], 3)
            self.assertTrue(any(l.get("source-layer") == "prg" for l in d["layers"]))
            self.assertTrue(raport[v])
        with open(os.path.join(k, "style.json"), "rb") as a, open(os.path.join(k, "style-moto-day.json"), "rb") as b:
            self.assertEqual(a.read(), b.read())
        # ten sam wynik co dawny STYLE-1.0.5.py (jeśli jest jeszcze w repozytorium i jest Pillow)
        stary = os.path.join(MAPGEN, "style", "STYLE-1.0.5.py")
        if os.path.isfile(stary):
            try:
                import PIL  # noqa: F401
            except ImportError:
                return
            k2 = os.path.join(self.tmp, "om2")
            style_beta(k2)
            subprocess.run([sys.executable, "-B", os.path.join(OPERATOR, "prepare_styles.py"), k2], check=True)
            out = os.path.join(self.tmp, "om2-105")
            subprocess.run([sys.executable, "-B", stary, k2, out], check=True, capture_output=True)
            for v in kafle.WARIANTY:
                self.assertEqual(W.czytaj_json(os.path.join(out, "style-%s.json" % v)), W.czytaj_json(os.path.join(k, "style-%s.json" % v)), v)
            self.assertEqual(W.czytaj_json(os.path.join(out, "sprite.json")), W.czytaj_json(os.path.join(k, "sprite.json")))

    def test_zly_sprite_wejsciowy(self):
        k = os.path.join(self.tmp, "om")
        style_beta(k)
        subprocess.run([sys.executable, "-B", os.path.join(OPERATOR, "prepare_styles.py"), k], check=True)
        with open(os.path.join(k, "sprite.png"), "ab") as f:
            f.write(b"x")
        with self.assertRaisesRegex(Exception, "sprite.png"):
            kafle.styl_105(k, OPERATOR)


class TestEtapKafle(Baza):
    def setUp(self):
        super().setUp()
        self.op = os.path.join(self.tmp, "operator")
        shutil.copytree(OPERATOR, self.op, ignore=shutil.ignore_patterns("__pycache__"))
        prg = b'{"type":"Feature","properties":{"level":2},"geometry":{"type":"LineString","coordinates":[[14,49],[24,55]]}}\n' * 50
        self.prg_gz = gzip.compress(prg, mtime=0)
        W.zapisz_json(os.path.join(self.op, "ZASOBY.json"), {"prg/prg-lines.geojsonseq.gz": {
            "sha256": hashlib.sha256(self.prg_gz).hexdigest(), "bytes": len(self.prg_gz),
            "rozpakowany_sha256": hashlib.sha256(prg).hexdigest(), "rozpakowany_bytes": len(prg)}})

    def ctx_kafle(self):
        c = self.ctx(operator=self.op)
        self.dane_osm(c, release="2026-12-10.0")
        os.makedirs(os.path.join(c.zasoby, "prg"))
        with open(os.path.join(c.zasoby, "prg", "prg-lines.geojsonseq.gz"), "wb") as f:
            f.write(self.prg_gz)
        for font in W.GLIFY[0]:
            os.makedirs(os.path.join(c.zasoby, "glyphs", font))
            for r in W.GLIFY[1]:
                with open(os.path.join(c.zasoby, "glyphs", font, r + ".pbf"), "wb") as f:
                    f.write(b"glif")
        W.zapisz_json(W.p(c, "poi-snapshot.json"), {"records": [], "excluded": []})
        W.zapisz_przebieg(c, "poi_snapshot")
        self.wywolania = []

        def przechwyt(cmd, env, cwd):
            if os.path.basename(cmd[0]) == "caffeinate":      # Mac: W.dlugie() dokłada „caffeinate -i”
                cmd = cmd[2:]
            if len(cmd) > 1 and cmd[1].endswith("apex-build-prg.sh"):
                self.wywolania.append((cmd, env))
                out, glyphs = cmd[3], cmd[4]
                with open(env["APEX_PRG_LINES"], "rb") as f:
                    self.assertTrue(f.read().startswith(b'{"type"'))
                style_beta(out)
                with open(os.path.join(out, "map.pmtiles"), "wb") as f:
                    f.write(b"PMTiles" + b"\0" * 100)
                shutil.copytree(glyphs, os.path.join(out, "glyphs"))
                os.makedirs(os.path.join(out, "core"))
                W.zapisz_json(env["APEX_RAPORT_KAFLE"], {"roads": 5, "poi": 2, "tree": 0})
                return True
            return False
        c.przechwyt = przechwyt
        return c

    def test_kafle(self):
        c = self.ctx_kafle()
        os.makedirs(W.p(c, "offline-map", "core"))   # pozostałość po nieudanej próbie
        open(W.p(c, "offline-map", "smiec"), "w").close()
        w = kafle.wykonaj(c)
        cmd, env = self.wywolania[0]
        self.assertEqual(env["MAPA_POI_SNAPSHOT"], W.p(c, "poi-snapshot.json"))
        self.assertEqual(env["APEX_MAP_BETA"], "1")
        self.assertEqual(env["APEX_PARALEL"], "4")
        self.assertEqual(env["MAPA_POI_BEZ"], "")
        self.assertTrue(env["PATH"].startswith(W.p(c, "bin") + os.pathsep))
        self.assertFalse(os.path.exists(W.p(c, "offline-map", "smiec")))
        self.assertEqual(sorted(os.listdir(W.p(c, "glyphs"))), ["Noto Sans Bold", "Noto Sans Regular"])
        self.assertIn("shield-red", W.czytaj_json(W.p(c, "offline-map", "sprite.json")))
        self.assertEqual(w["warstwy"]["roads"], 5)
        self.assertEqual(env["MAPA_APEX_TLO_EUROPA"], "1")
        self.assertFalse(os.path.exists(W.p(c, "scratch", "prg.geojsonseq")))
        self.assertNotEqual(W.przebieg(c, "kafle"), "brak")

    def test_kafle_z_caffeinate(self):
        """Mac: polecenie zaczyna się od „caffeinate -i” (25.12 test_kafle padał przez to tylko na Macu)."""
        shim(self.bin, "caffeinate", "import os, sys; os.execvp(sys.argv[2], sys.argv[2:])\n")
        self.test_kafle()

    def test_drogi_polne_poza_kaflami(self):
        with open(os.path.join(OPERATOR, "legacy", "apex-build-prg.sh"), encoding="utf-8") as f:
            t = f.read()
        self.assertIn("ROAD_CLASSES+=,tertiary_link; fi", t)
        self.assertIn('if fl "${MAPA_APEX_POLNE:-0}"; then ROAD_CLASSES+=,track; fi', t)

    def test_zly_prg(self):
        c = self.ctx_kafle()
        with open(os.path.join(c.zasoby, "prg", "prg-lines.geojsonseq.gz"), "ab") as f:
            f.write(b"x")
        with self.assertRaisesRegex(Exception, "inną sumę niż w mapgen/operator/ZASOBY.json"):
            kafle.wykonaj(c)
        self.assertEqual(self.wywolania, [])

    def test_zasoby_prg_zgodne_z_operatorem(self):
        z = W.czytaj_json(os.path.join(OPERATOR, "ZASOBY.json"))["prg/prg-lines.geojsonseq.gz"]
        prov = W.czytaj_json(os.path.join(OPERATOR, "prg", "PRG-PROVENANCE.json"))
        self.assertEqual(z["sha256"], prov["geojsonseq_sha256"])


# ---------------------------------------------------------------- rdzeń: kontrola POI
class TestPOI(unittest.TestCase):
    S = {"records": [{"lat": 52.1, "lon": 21.0, "category_id": 10, "keys": ["overture:a"], "brand": "Orlen"},
                     {"lat": 52.2, "lon": 21.1, "category_id": 19, "access": "public", "name": "P1"},
                     {"lat": 52.3, "lon": 21.2, "category_id": 19}],
         "excluded": [{"lat": 52.4, "lon": 21.3, "category_id": 10, "reason": "historical_brand"}]}

    def test_zgodne(self):
        P = [{"latE6": 52100000, "lonE6": 21000000, "k": 10, "brand": "Orlen"}, {"latE6": 52200000, "lonE6": 21100000, "k": 19},
             {"latE6": 52300000, "lonE6": 21200000, "k": 19}]
        r = rdzen.sprawdz_poi(P, self.S)
        self.assertEqual(r["zgodne"], 3)
        self.assertEqual(r["parkingi_publiczne_z_danymi"], 1)

    def test_spoza_snapshotu(self):
        P = [{"latE6": 52100000, "lonE6": 21000000, "k": 10}, {"latE6": 52400000, "lonE6": 21300000, "k": 10, "name": "Bliska"}]
        with self.assertRaisesRegex(Exception, r"1 wierszy spoza snapshotu \(w tym 1 wykluczonych\)"):
            rdzen.sprawdz_poi(P, self.S)

    def test_zamkniete_i_pusty(self):
        S = {"records": [{"lat": 50.0, "lon": 20.0, "category_id": 11, "status": "closed"}], "excluded": []}
        with self.assertRaisesRegex(Exception, "zamkniętych"):
            rdzen.sprawdz_poi([{"latE6": 50000000, "lonE6": 20000000, "k": 11}], S)
        with self.assertRaisesRegex(Exception, "pusty"):
            rdzen.sprawdz_poi([], S)

    def test_snapshot_z_innego_pbf(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        pe = os.path.join(d, "s.json")
        W.zapisz_json(pe, {"sources": {"osm": {"pbf_sha256": "a" * 64}}, "poi_generation_id": "x", "records": [{}]})
        poi_snapshot.sprawdz_snapshot(pe, {"poland": {"sha256": "a" * 64}})
        with self.assertRaisesRegex(Exception, "innego PBF"):
            poi_snapshot.sprawdz_snapshot(pe, {"poland": {"sha256": "b" * 64}})


# ---------------------------------------------------------------- ciekawe: filtr
class TestCiekawe(unittest.TestCase):
    def test_filtr(self):
        rows = [{"n": "Zamek Królewski", "k": "zamki"}, {"n": "Krzyż przydrożny", "k": "zabytki"}, {"n": "Kapliczka św. Jana"},
                {"n": "Ruiny kościoła"}, {"n": "Ruiny zamku w Chęcinach"}, {"n": "Krzyż na Giewoncie (góra)"}, {"n": "Figura Matki Bożej"},
                {"n": "Ruiny dworu"}, {"n": "Wzgórze Krzyżowe"}, {"n": "Muzeum"}, {"n": ""}]
        keep, drop = ciekawe.filtruj_ciekawe(rows)
        self.assertEqual([r["n"] for r in drop], ["Krzyż przydrożny", "Kapliczka św. Jana", "Ruiny kościoła", "Figura Matki Bożej"])
        self.assertIn("Wzgórze Krzyżowe", [r["n"] for r in keep])
        with self.assertRaises(Exception):
            ciekawe.filtruj_ciekawe({"a": 1})

    def test_filtr_pliku(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        pe = os.path.join(d, "ciekawe.json")
        W.zapisz_json(pe, [{"n": "Kaplica", "k": "zabytki", "lat": 50, "lon": 20}, {"n": "Zamek", "k": "zamki"}])
        self.assertEqual(ciekawe.filtruj_plik(pe, os.path.join(d, "wyk.json")), (1, 1))
        self.assertEqual(W.czytaj_json(os.path.join(d, "wyk.json")), [{"n": "Kaplica", "k": "zabytki", "lat": 50, "lon": 20}])

    def test_filtr_osmium_bez_kapliczek(self):
        self.assertFalse(any("wayside" in x for x in ciekawe.FILTR_CIEKAWE))


# ---------------------------------------------------------------- Wikipedia: uzupełnianie opisów
class FakeMiejsca:
    def __init__(self, odpowiedzi):
        self.odp = list(odpowiedzi)
        self.wywolania = []

    @staticmethod
    def skroc(t):
        return t[:20]

    def pobierz_wiki(self, tytuly):
        self.wywolania.append(list(tytuly))
        x = self.odp.pop(0) if self.odp else None
        if isinstance(x, Exception):
            raise x
        return {t: ("Opis %s bardzo długi tekst." % t, "https://x/%s.jpg" % t, 1234) for t in tytuly}


class TestWiki(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.m = os.path.join(self.d, "miejsca.json")
        self.c = os.path.join(self.d, "wiki-cache.json")
        W.zapisz_json(self.m, {"n": 3, "miejsca": [{"n": "A", "t": "Zamek A", "o": ""}, {"n": "B", "t": "Zamek B", "o": "jest"},
                                                   {"n": "C", "t": "Jezioro C", "o": ""}]})
        W.zapisz_json(self.c, {"Zamek B": {"o": "jest", "z": "", "d": 5}})

    def blad429(self, ra="7"):
        return urllib.error.HTTPError("https://pl.wikipedia.org", 429, "Too Many", {"Retry-After": ra} if ra else {}, io.BytesIO())

    def test_429_retry_after(self):
        mj = FakeMiejsca([self.blad429("7"), self.blad429(None), None])
        przerwy = []
        r = dem_wikipedia.uzupelnij_opisy(self.m, self.c, mj, log=lambda t: None, spij=przerwy.append, pauza=0)
        self.assertEqual(przerwy, [7, 60])   # jak w wiki_fill: przerwa rośnie także po Retry-After
        self.assertEqual(r["uzupelniono_miejsc"], 2)
        self.assertEqual(r["bez_opisu"], 0)
        self.assertEqual(mj.wywolania[0], ["Jezioro C", "Zamek A"])
        d = W.czytaj_json(self.m)
        self.assertEqual(d["miejsca"][0]["o"], "Opis Zamek A bardzo ")
        self.assertEqual(W.czytaj_json(self.c)["Zamek A"]["d"], 1234)
        # ponownie: wszystko w pamięci, bez sieci
        mj2 = FakeMiejsca([])
        self.assertEqual(dem_wikipedia.uzupelnij_opisy(self.m, self.c, mj2, log=lambda t: None, spij=lambda s: None)["tytulow_do_pobrania"], 0)
        self.assertEqual(mj2.wywolania, [])

    def test_limit_czasu_i_trwale_429(self):
        mj = FakeMiejsca([self.blad429("1")] * 20)
        r = dem_wikipedia.uzupelnij_opisy(self.m, self.c, mj, log=lambda t: None, spij=lambda s: None, pauza=0)
        self.assertIn("429", r["przerwano"])
        self.assertEqual(r["bez_opisu"], 2)
        zegar = iter([0, 10000])
        r2 = dem_wikipedia.uzupelnij_opisy(self.m, self.c, FakeMiejsca([]), log=lambda t: None, spij=lambda s: None, max_s=60,
                                           zegar=lambda: next(zegar))
        self.assertEqual(r2["przerwano"], "limit czasu")

    def test_inny_blad_partii_nie_przerywa(self):
        mj = FakeMiejsca([urllib.error.URLError("brak sieci"), None])
        r = dem_wikipedia.uzupelnij_opisy(self.m, self.c, mj, log=lambda t: None, spij=lambda s: None, partia=1, pauza=0)
        self.assertEqual(r["bledy_partii"], 1)
        self.assertEqual(r["uzupelniono_miejsc"], 1)

    def test_prawdziwy_miejsca_py_ma_funkcje(self):
        mj = dem_wikipedia.wczytaj_miejsca_py(os.path.join(OPERATOR, "bin-pomocnicze", "miejsca.py"))
        self.assertTrue(callable(mj.pobierz_wiki) and callable(mj.skroc))


class TestBladEtapu(unittest.TestCase):
    def test_klasa_z_silnika(self):
        class BladEtapu(Exception):
            pass
        fake = type(sys)("silnik")
        fake.BladEtapu = BladEtapu
        with mock.patch.dict(sys.modules, {"silnik": fake}):
            self.assertIsInstance(W.blad("x"), BladEtapu)
        importlib.invalidate_caches()


if __name__ == "__main__":
    unittest.main()
