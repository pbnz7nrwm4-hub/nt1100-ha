"""Stacja jako serwer aplikacji Apex: odczyt wersji z APK, klucz aplikacji (401), manifest i Range (206/416),
konfiguracja, dziennik z tabletu, wgrywanie z walidacją za PIN-em, tylko LAN."""
import http.client
import importlib.util
import io
import json
import os
import struct
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "stacja"))
import apex  # noqa: E402
import dodatek_zastepczy  # noqa: E402

# osobna kopia modułu stacja (własny katalog), żeby nie kolidować z innymi testami, które ustawiają środowisko przy imporcie
_T = tempfile.mkdtemp(prefix="apex-test-")
os.environ.setdefault("STACJA_KATALOG", _T)
_spec = importlib.util.spec_from_file_location("stacja_dla_apex", os.path.join(HERE, "..", "stacja", "stacja.py"))
S = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(S)


def axml(pakiet, vc, vn, utf8):
    """Minimalny binarny AndroidManifest.xml: <manifest package versionCode versionName>."""
    napisy = ["manifest", "package", "versionCode", "versionName", pakiet, vn]

    def jeden(s):
        if utf8:
            b = s.encode()
            return bytes([len(s), len(b)]) + b + b"\0"
        return struct.pack("<H", len(s)) + s.encode("utf-16-le") + b"\0\0"
    dane, offs = b"", []
    for s in napisy:
        offs.append(len(dane))
        dane += jeden(s)
    while len(dane) % 4:
        dane += b"\0"
    start = 28 + 4 * len(napisy)
    pool = struct.pack("<HHIIIIII", 1, 28, start + len(dane), len(napisy), 0, 0x100 if utf8 else 0, start, 0)
    pool += b"".join(struct.pack("<I", o) for o in offs) + dane
    # atrybuty: ns, name, raw, size/res0/type, data
    atr = [(0xFFFFFFFF, 1, 4, 8, 0, 3, 4),          # package = ciąg 4
           (0xFFFFFFFF, 2, 0xFFFFFFFF, 8, 0, 0x10, vc),  # versionCode = int
           (0xFFFFFFFF, 3, 5, 8, 0, 3, 5)]            # versionName = ciąg 5
    el = struct.pack("<HHIII", 0x102, 16, 36 + 20 * len(atr), 1, 0xFFFFFFFF)
    el += struct.pack("<IIHHHHHH", 0xFFFFFFFF, 0, 20, 20, len(atr), 0, 0, 0)
    for a in atr:
        el += struct.pack("<IIIHBBI", *a)
    cialo = pool + el
    return struct.pack("<HHI", 3, 8, 8 + len(cialo)) + cialo


def apk(pakiet="pl.nt1100", vc=2, vn="0.2.0", utf8=True, manifest=True):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        # stały znacznik czasu: dwa wywołania apk() w różnych sekundach dają te same bajty (wcześniej test bywał losowo czerwony)
        if manifest:
            z.writestr(zipfile.ZipInfo("AndroidManifest.xml", (2026, 1, 1, 0, 0, 0)), axml(pakiet, vc, vn, utf8))
        z.writestr(zipfile.ZipInfo("classes.dex", (2026, 1, 1, 0, 0, 0)), b"dex" * 1000)
    return b.getvalue()


PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 20
UWAGI = [{"id": "1764357000-aaaa1111", "tekst": "Za mały przycisk", "wersja": "0.3.27", "kto": "Tomek", "czas": 1764357000, "obrazy": ["0.png"]},
         {"id": "1764358000-bbbb2222", "tekst": "Brak ulicy", "czas": 1764358000, "obrazy": []}]


class Obca(BaseHTTPRequestHandler):
    """Udaje serwis Ekipy (POST /v1/uwagi, /v1/uwaga-plik z X-Admin) i silnik map (GET /apex/manifest.json)."""
    adres, dodane = "https://ekipa.example.org", []

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path in ("/status.json", "/apex-mapy/status.json"):
            return self.odp(200, json.dumps({"etap": "czeka", "ostatnia_budowa": "2026-11-20", "postep": 0.5, "zagniezdzone": {"a": 1}}).encode())
        if self.path == "/api/nav/apex-para":
            if self.headers.get("X-Klucz") != "klucz123":
                return self.odp(401, b"{}")
            return self.odp(200, json.dumps({"ok": True, "adres_spoza_domu": "https://dodatek.example/", "tomtom_key": "tt-z-dodatku",
                                             "here_key": "here-z-dodatku", "google_key": "gp-z-dodatku", "zuzycie": {"month": time.strftime("%Y-%m", time.gmtime()),
                                                                                       "tomtom": 7, "here": 3}}).encode())
        if self.path == "/apex/manifest.json":
            return self.odp(200, b'{"bytes":123456789,"sha256":"' + b"a" * 64 + b'","built":"2026-11-28T03:00:00Z"}')
        self.odp(404, b"{}")

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        d = json.loads(self.rfile.read(n) or b"{}")
        if self.path == "/places":
            if self.headers.get("X-Goog-Api-Key") != "gp-key":
                return self.odp(403, b"{}")
            assert "places.fuelOptions" in self.headers.get("X-Goog-FieldMask", "")
            assert d["includedTypes"] == ["gas_station"] and d["locationRestriction"]["circle"]["radius"] == 10000.0
            return self.odp(200, json.dumps({"places": [
                {"id": "p1", "displayName": {"text": "Stacja A"}, "location": {"latitude": 50.1, "longitude": 19.0},
                 "fuelOptions": {"fuelPrices": [{"type": "DIESEL", "price": {"currencyCode": "PLN", "units": "6", "nanos": 190000000},
                                                 "updateTime": "2026-11-28T10:00:00Z"}]}},
                {"id": "p2", "displayName": {"text": "Stacja B"}, "location": {"latitude": 50.2, "longitude": 19.1}}]}).encode())
        if self.headers.get("X-Admin") != "adm-ekipy":
            return self.odp(401, b"{}")
        if self.path == "/v1/planer-ludzie":
            return self.odp(200, json.dumps({"adres": Obca.adres, "ludzie": [{"id": "a" * 24, "imie": "Marek"}]}).encode())
        if self.path == "/v1/planer-dodaj" and d == {"imie": "Marek", "admin": False}:
            return self.odp(409, b'{"error":"taken"}')
        if self.path == "/v1/planer-dodaj":
            Obca.dodane.append(d)
            return self.odp(200, json.dumps({"id": "b" * 24, "kod": "ABCDEFGH2345", "do": 1800000000}).encode())
        if self.path == "/v1/planer-usun" and d == {"id": "a" * 24}:
            return self.odp(200, b"{}")
        if self.path == "/v1/uwagi":
            return self.odp(200, json.dumps({"uwagi": UWAGI}).encode())
        if self.path == "/v1/uwaga-plik" and d == {"id": UWAGI[0]["id"], "plik": "0.png"}:
            return self.odp(200, PNG, "image/png")
        self.odp(404, b"{}")

    def odp(self, kod, t, typ="application/json"):
        self.send_response(kod)
        self.send_header("Content-Type", typ)
        self.send_header("Content-Length", str(len(t)))
        self.end_headers()
        self.wfile.write(t)


class Apex(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kat = tempfile.mkdtemp(prefix="apex-dane-")
        apex.otworz(cls.kat)
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), S.H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.port = cls.srv.server_port

    def zadaj(self, metoda, sciezka, dane=None, naglowki=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = dict(naglowki or {})
        if isinstance(dane, (dict, list)):
            dane = json.dumps(dane).encode()
            h.setdefault("Content-Type", "application/json")
        c.request(metoda, sciezka, body=dane, headers=h)
        r = c.getresponse()
        t = r.read()
        c.close()
        return r.status, dict(r.getheaders()), t

    def js(self, *a, **k):
        s, h, t = self.zadaj(*a, **k)
        return s, json.loads(t or b"{}")

    # ---- odczyt wersji z APK
    def test_manifest_utf8_i_utf16(self):
        for u8 in (True, False):
            m = apex.czytaj_manifest(axml("pl.nt1100", 17, "0.3.1-ą", u8))
            self.assertEqual((m["pakiet"], m["versionCode"], m["versionName"]), ("pl.nt1100", 17, "0.3.1-ą"))
        p = os.path.join(self.kat, "t.apk")
        with open(p, "wb") as f:
            f.write(apk(vc=9, vn="1.0"))
        self.assertEqual(apex.czytaj_apk(p)["versionCode"], 9)
        with open(p, "wb") as f:
            f.write(b"to nie zip")
        with self.assertRaises(ValueError):
            apex.czytaj_apk(p)
        with open(p, "wb") as f:
            f.write(apk(manifest=False))
        with self.assertRaises(ValueError):
            apex.czytaj_apk(p)

    # ---- całość
    def test_calosc(self):
        # klucz aplikacji nie ustawiony albo zły = 401 wszędzie
        for sc in ("/api/nav/apex/app/manifest.json", "/api/nav/apex/app/apex.apk", "/api/nav/apex/config"):
            self.assertEqual(self.zadaj("GET", sc)[0], 401)
            self.assertEqual(self.zadaj("GET", sc, naglowki={"X-Klucz": "cokolwiek"})[0], 401)
        self.assertEqual(self.zadaj("POST", "/api/nav/apex/log", b"x")[0], 401)
        # GUI: bez PIN-u tylko stan minimalny; pierwszy PIN daje sesję
        self.assertEqual(self.js("GET", "/api/apex/stan")[1], {"zalogowany": False, "pin_ustawiony": False})
        self.assertEqual(self.zadaj("GET", "/api/apex/sekrety")[0], 401)
        self.assertEqual(self.js("POST", "/api/apex/pin", {"pin": "12"})[0], 400)
        s, j = self.js("POST", "/api/apex/pin", {"pin": "4821"})
        self.assertEqual(s, 200)
        G = {"X-Sesja": j["sesja"]}
        self.assertEqual(self.js("POST", "/api/apex/pin", {"pin": "0000"})[0], 401)  # drugi raz bez sesji nie wolno
        self.assertEqual(self.js("POST", "/api/apex/login", {"pin": "zly"})[0], 401)
        self.assertEqual(self.js("POST", "/api/apex/login", {"pin": "4821"})[0], 200)
        # klucze
        self.assertEqual(self.js("POST", "/api/apex/ustawienia", {"kluczApp": "krotki"}, G)[0], 400)
        self.assertEqual(self.js("POST", "/api/apex/ustawienia", {"kluczApp": "generuj", "tomtomKey": "TT-123"}, G)[0], 200)
        sek = self.js("GET", "/api/apex/sekrety", naglowki=G)[1]
        K = {"X-Klucz": sek["kluczApp"]}
        self.assertGreaterEqual(len(sek["kluczApp"]), 20)
        st = self.js("GET", "/api/apex/stan", naglowki=G)[1]
        self.assertTrue(st["tomtom_ustawiony"] and st["klucz_app_ustawiony"])
        self.assertNotIn("TT-123", json.dumps(st))  # stan nie zdradza kluczy
        self.assertEqual(self.js("GET", "/api/nav/apex/config", naglowki=K)[1]["tomtomKey"], "TT-123")
        # 1.3.1: dystrybucja APK ze Stacji domyślnie wyłączona (aktualizacje idą z apex-pobieranie); config i dziennik działają
        s, j = self.js("GET", "/api/nav/apex/app/manifest.json", naglowki=K)
        self.assertEqual(s, 404)
        self.assertIn("wyłączona", j["blad"])
        self.assertEqual(self.zadaj("GET", "/api/nav/apex/app/apex.apk", naglowki=K)[0], 404)
        self.assertEqual(self.js("POST", "/api/apex/wgraj", apk(vc=1), G)[0], 409)
        self.assertFalse(self.js("GET", "/api/apex/stan", naglowki=G)[1]["apk_aktywne"])
        self.assertEqual(self.js("POST", "/api/apex/ustawienia", {"apkAktywne": True}, G)[0], 200)
        self.assertTrue(self.js("GET", "/api/apex/stan", naglowki=G)[1]["apk_aktywne"])
        # brak wersji: 404
        self.assertEqual(self.zadaj("GET", "/api/nav/apex/app/manifest.json", naglowki=K)[0], 404)
        # walidacja wgrywania
        W = lambda b, q="": self.js("POST", "/api/apex/wgraj" + q, b, G)  # noqa: E731
        self.assertEqual(W(apk(pakiet="com.inny"))[0], 400)
        self.assertIn("pakiet", W(apk(pakiet="com.inny"))[1]["blad"])
        self.assertEqual(W(b"nie apk")[0], 400)
        self.assertEqual(W(apk(manifest=False))[0], 400)
        s, j = W(apk(vc=5, vn="0.1.0"))
        self.assertEqual((s, j["wersja"]["versionCode"], j["wersja"]["versionName"]), (200, 5, "0.1.0"))
        self.assertEqual(W(apk(vc=5, vn="0.1.0b"))[0], 409)   # równy
        self.assertEqual(W(apk(vc=3, vn="0.0.9"))[0], 409)    # niższy
        self.assertEqual(W(apk(vc=3, vn="0.0.9"), "?wymus=1")[0], 200)  # świadomie
        self.assertEqual(W(apk(vc=6, vn="0.2.0", utf8=False))[0], 200)
        # wersja z formularza, gdy plik nieczytelny (zip bez manifestu) – tylko z „wymuś”
        self.assertEqual(W(apk(manifest=False), "?vc=7&vn=0.3.0")[0], 400)
        self.assertEqual(W(apk(manifest=False), "?vc=7&vn=0.3.0&wymus=1")[0], 200)
        self.assertEqual([x["versionCode"] for x in self.js("GET", "/api/apex/stan", naglowki=G)[1]["wersje"]], [7, 6, 5, 3])
        # bieżąca = ostatnio wgrana; można ustawić inną
        m = self.js("GET", "/api/nav/apex/app/manifest.json", naglowki=K)[1]
        self.assertEqual((m["versionCode"], m["versionName"]), (7, "0.3.0"))
        self.assertEqual(self.js("POST", "/api/apex/biezaca", {"versionCode": 6}, G)[0], 200)
        s, h, t = self.zadaj("GET", "/api/nav/apex/app/manifest.json", naglowki=K)
        m = json.loads(t)
        self.assertEqual(m["versionCode"], 6)
        pelny = apk(vc=6, vn="0.2.0", utf8=False)
        self.assertEqual((m["bytes"], len(m["sha256"])), (len(pelny), 64))
        # plik: 200 z długością, Range 206 / 416
        s, h, t = self.zadaj("GET", "/api/nav/apex/app/apex.apk", naglowki=K)
        self.assertEqual((s, t, h["Accept-Ranges"], int(h["Content-Length"])), (200, pelny, "bytes", len(pelny)))
        s, h, t = self.zadaj("GET", "/api/nav/apex/app/apex.apk", naglowki=dict(K, Range="bytes=10-19"))
        self.assertEqual((s, t, h["Content-Range"]), (206, pelny[10:20], "bytes 10-19/%d" % len(pelny)))
        s, h, t = self.zadaj("GET", "/api/nav/apex/app/apex.apk", naglowki=dict(K, Range="bytes=%d-" % (len(pelny) - 5)))
        self.assertEqual((s, t), (206, pelny[-5:]))
        s, h, t = self.zadaj("GET", "/api/nav/apex/app/apex.apk", naglowki=dict(K, Range="bytes=-7"))
        self.assertEqual((s, t), (206, pelny[-7:]))
        s, h, t = self.zadaj("GET", "/api/nav/apex/app/apex.apk", naglowki=dict(K, Range="bytes=%d-" % len(pelny)))
        self.assertEqual((s, h["Content-Range"]), (416, "bytes */%d" % len(pelny)))
        # usuwanie: z potwierdzeniem; bieżącej i jedynej nie bez „wymuś”
        self.assertEqual(self.js("POST", "/api/apex/usun", {"versionCode": 3}, G)[0], 400)
        self.assertEqual(self.js("POST", "/api/apex/usun", {"versionCode": 6, "potwierdz": True}, G)[0], 409)
        for vc in (3, 5, 7):
            self.assertEqual(self.js("POST", "/api/apex/usun", {"versionCode": vc, "potwierdz": True}, G)[0], 200)
        self.assertEqual(self.js("POST", "/api/apex/usun", {"versionCode": 6, "potwierdz": True}, G)[0], 409)  # jedyna i bieżąca
        self.assertEqual(self.js("POST", "/api/apex/usun", {"versionCode": 6, "potwierdz": True, "wymus": True}, G)[0], 200)
        self.assertEqual(self.zadaj("GET", "/api/nav/apex/app/manifest.json", naglowki=K)[0], 404)
        # dziennik z tabletu: tekst i zip, nazwa z datą i wersją aplikacji; limit 5 MB
        s, j = self.js("POST", "/api/nav/apex/log", b"linia 1\nlinia 2\n", dict(K, **{"User-Agent": "Apex/0.2.0"}))
        self.assertEqual(s, 200)
        self.assertRegex(j["plik"], r"^apex-\d{8}-\d{6}-v0\.2\.0\.txt$")
        s, j2 = self.js("POST", "/api/nav/apex/log", b"PK\x03\x04dane", dict(K, **{"User-Agent": "Apex/../x"}))
        self.assertTrue(j2["plik"].endswith(".zip") and "/" not in j2["plik"])
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.putrequest("POST", "/api/nav/apex/log")
        c.putheader("X-Klucz", K["X-Klucz"])
        c.putheader("Content-Length", str((5 << 20) + 1))
        c.endheaders()
        self.assertEqual(c.getresponse().status, 413)
        c.close()
        lst = self.js("GET", "/api/apex/stan", naglowki=G)[1]["dzienniki"]
        self.assertEqual(len(lst), 2)
        s, h, t = self.zadaj("GET", "/api/apex/dziennik/%s?podglad=1" % j["plik"], naglowki=G)
        self.assertEqual((s, t), (200, b"linia 1\nlinia 2\n"))
        s, h, t = self.zadaj("GET", "/api/apex/dziennik/" + j2["plik"], naglowki=G)
        self.assertEqual((s, t), (200, b"PK\x03\x04dane"))
        self.assertEqual(self.zadaj("GET", "/api/apex/dziennik/..%2f..%2fustawienia.json", naglowki=G)[0], 404)
        # ostatni kontakt tabletu
        k = self.js("GET", "/api/apex/stan", naglowki=G)[1]["kontakt"]
        self.assertTrue(k["ip"] == "127.0.0.1" and k["ts"])
        # route.ntr: 501; tylko LAN: ślad serwera pośredniego = 403
        self.assertEqual(self.zadaj("POST", "/api/nav/apex/route.ntr", b"{}", K)[0], 501)
        self.assertEqual(self.zadaj("GET", "/api/nav/apex/config", naglowki=dict(K, **{"X-Forwarded-For": "1.2.3.4"}))[0], 403)
        self.assertEqual(self.zadaj("GET", "/api/apex/stan", naglowki={"Cf-Connecting-Ip": "1.2.3.4"})[0], 403)
        # sekrety tylko w pliku 0600 w katalogu danych
        self.assertEqual(oct(os.stat(os.path.join(self.kat, "apex", "ustawienia.json")).st_mode & 0o777), "0o600")
        # strona
        s, h, t = self.zadaj("GET", "/apex")
        self.assertTrue(s == 200 and b"Wgraj APK" in t)
        s, h, t = self.zadaj("GET", "/qrcode.js")   # biblioteka QR serwowana lokalnie
        self.assertTrue(s == 200 and b"qrcode" in t and "javascript" in h["Content-Type"])

    def test_uwagi_i_mapa(self):
        obca = ThreadingHTTPServer(("127.0.0.1", 0), Obca)
        threading.Thread(target=obca.serve_forever, daemon=True).start()
        adres = "http://127.0.0.1:%d" % obca.server_port
        stara = apex.A
        apex.otworz(tempfile.mkdtemp(prefix="apex-uw-"))
        srv = ThreadingHTTPServer(("127.0.0.1", 0), S.H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.port = srv.server_port
        apex.EKIPA_URL = adres
        try:
            G = {"X-Sesja": self.js("POST", "/api/apex/pin", {"pin": "4821"})[1]["sesja"]}
            self.assertEqual(self.zadaj("GET", "/api/apex/uwagi")[0], 401)       # bez PIN-u nie
            s, j = self.js("GET", "/api/apex/uwagi", naglowki=G)                  # bez klucza Ekipy: podpowiedź
            self.assertEqual(s, 409)
            self.assertIn("klucz administratora", j["blad"])
            self.js("POST", "/api/apex/ustawienia", {"ekipaAdmin": "zly"}, G)
            self.assertIn("odrzucił", self.js("GET", "/api/apex/uwagi", naglowki=G)[1]["blad"])
            self.js("POST", "/api/apex/ustawienia", {"ekipaAdmin": "adm-ekipy"}, G)
            lst = self.js("GET", "/api/apex/uwagi", naglowki=G)[1]["uwagi"]
            self.assertEqual([u["tekst"] for u in lst], ["Brak ulicy", "Za mały przycisk"])  # najnowsze pierwsze
            self.assertTrue(all(u["zalatwiona"] is None for u in lst))
            self.assertNotIn("adm-ekipy", json.dumps(self.js("GET", "/api/apex/stan", naglowki=G)[1]))
            # zrzut przez Stację (przeglądarka nie zna klucza Ekipy)
            s, h, t = self.zadaj("GET", "/api/apex/uwaga-plik/%s/0.png" % UWAGI[0]["id"], naglowki=G)
            self.assertEqual((s, t, h["Content-Type"]), (200, PNG, "image/png"))
            self.assertEqual(self.zadaj("GET", "/api/apex/uwaga-plik/..%2f..%2fx/0.png", naglowki=G)[0], 404)
            # status załatwione i powrót
            self.assertEqual(self.js("POST", "/api/apex/uwaga-status", {"id": "zle"}, G)[0], 400)
            self.js("POST", "/api/apex/uwaga-status", {"id": UWAGI[0]["id"], "zalatwiona": True}, G)
            lst = self.js("GET", "/api/apex/uwagi", naglowki=G)[1]["uwagi"]
            self.assertEqual([bool(u["zalatwiona"]) for u in lst], [False, True])
            self.js("POST", "/api/apex/uwaga-status", {"id": UWAGI[0]["id"], "zalatwiona": False}, G)
            self.assertFalse(any(u["zalatwiona"] for u in self.js("GET", "/api/apex/uwagi", naglowki=G)[1]["uwagi"]))
            # planer: imię wchodzi, wychodzi gotowy link; kod sam w sobie nigdzie nie zostaje
            self.assertEqual(self.zadaj("GET", "/api/apex/planer")[0], 401)
            self.assertEqual(self.zadaj("POST", "/api/apex/planer-dodaj", {"imie": "Tomek"})[0], 401)
            self.assertEqual(self.js("GET", "/api/apex/planer", naglowki=G)[1]["ludzie"][0]["imie"], "Marek")
            s, j = self.js("POST", "/api/apex/planer-dodaj", {"imie": "Tomek", "admin": "tak", "obce": 1}, G)
            self.assertEqual((s, j["link"], j["do"]), (200, "https://ekipa.example.org/planer#zapros=ABCDEFGH2345", 1800000000))
            self.assertEqual(Obca.dodane, [{"imie": "Tomek", "admin": False}])
            s, j = self.js("POST", "/api/apex/planer-dodaj", {"imie": "Marek"}, G)
            self.assertEqual(s, 409)
            self.assertIn("już w planerze", j["blad"])
            self.assertEqual(self.js("POST", "/api/apex/planer-usun", {"id": "a" * 24}, G)[0], 200)
            self.assertIn("nie ma jeszcze planera", self.js("POST", "/api/apex/planer-link", {"id": "a" * 24}, G)[1]["blad"])
            Obca.adres = "javascript:alert(1)"
            self.assertIn("EKIPA_ADRES", self.js("POST", "/api/apex/planer-dodaj", {"imie": "Tomek"}, G)[1]["blad"])
            Obca.adres = "https://ekipa.example.org"
            # serwis Ekipy wyłączony = czytelny błąd, nie awaria
            apex.EKIPA_URL = "http://127.0.0.1:1"
            self.assertEqual(self.js("GET", "/api/apex/uwagi", naglowki=G)[0], 502)
            # stan paczki mapy
            self.assertEqual(self.js("GET", "/api/apex/mapa", naglowki=G)[1], {"ustawiona": False})
            self.assertEqual(self.js("POST", "/api/apex/ustawienia", {"mapaUrl": "http://u:p@x/ścieżka"}, G)[0], 400)
            self.js("POST", "/api/apex/ustawienia", {"mapaUrl": adres + "/"}, G)
            m = self.js("GET", "/api/apex/mapa", naglowki=G)[1]
            self.assertEqual((m["ok"], m["bytes"], m["built"]), (True, 123456789, "2026-11-28T03:00:00Z"))
            # dane dodatku HA do kodu QR (parowanie jednym kodem): walidacja, klucz tylko przez /sekrety
            self.assertEqual(self.js("POST", "/api/apex/ustawienia", {"dodatekUrl": "http://x/sciezka"}, G)[0], 400)
            self.assertEqual(self.js("POST", "/api/apex/ustawienia", {"dodatekUrl": "http://127.0.0.1:8098/", "dodatekKlucz": " kl ucz\n123 "}, G)[0], 200)
            st = self.js("GET", "/api/apex/stan", naglowki=G)[1]
            self.assertEqual((st["dodatek_url"], st["dodatek_klucz_ustawiony"]), ("http://127.0.0.1:8098", True))
            self.assertNotIn("klucz123", json.dumps(st))
            self.assertEqual(self.js("GET", "/api/apex/sekrety", naglowki=G)[1]["dodatekKlucz"], "klucz123")
            # 1.4.4: Stacja pobiera z dodatku adres spoza domu i TomTom (bez przeklejania)
            dod = dodatek_zastepczy.uruchom(Obca, "klucz123")
            self.addCleanup(dod.shutdown)
            self.js("POST", "/api/apex/ustawienia", {"dodatekUrl": "http://127.0.0.1:%d" % dod.server_port}, G)
            s_, z = self.js("POST", "/api/apex/z-dodatku", {}, G)
            self.assertEqual((s_, z.get("dodatek_url_zew"), z.get("tomtom")), (200, "https://dodatek.example", True))
            self.assertEqual(self.js("GET", "/api/apex/sekrety", naglowki=G)[1]["tomtomKey"], "tt-z-dodatku")
            # 1.4.6: klucz HERE z dodatku, liczniki korków (aplikacja przy /config + dodatek) w Stanie usług
            self.assertTrue(z.get("here") and z.get("google"))
            self.assertEqual(self.js("GET", "/api/apex/sekrety", naglowki=G)[1]["googlePlacesKey"], "gp-z-dodatku")
            self.assertEqual(self.js("GET", "/api/apex/sekrety", naglowki=G)[1]["hereKey"], "here-z-dodatku")
            m = time.strftime("%Y-%m", time.gmtime())
            zz = urllib.parse.quote(json.dumps({"c": {"TOMTOM.INCIDENTS": m + "/12", "HERE.ROUTING": m + "/4", "ZLE": "x/1", "HERE.DAY": "zle"}}))
            self.js("POST", "/api/apex/ustawienia", {"kluczApp": "klucz-aplikacji-123"}, G)
            c = self.js("GET", "/api/nav/apex/config?z=" + zz, naglowki={"X-Klucz": "klucz-aplikacji-123"})[1]
            self.assertEqual(c["hereKey"], "here-z-dodatku")
            k = self.js("GET", "/api/apex/uslugi", naglowki=G)[1]["korki"]
            self.assertEqual(k["app"], {"TOMTOM.INCIDENTS": 12, "HERE.ROUTING": 4})
            self.assertEqual(k["dodatek"], {"tomtom": 7, "here": 3})
            self.assertEqual(dod.jawne, [])      # N-03: klucz ekranu ani razu nie poszedł po zwykłym http
            self.assertEqual(self.js("POST", "/api/apex/ustawienia", {"hereKey": "a b"}, G)[0], 400)
            self.assertEqual(self.js("POST", "/api/apex/z-dodatku", {})[0] in (401, 403), True)
            # adresy poza domem do QR: tylko https bez ścieżki, widoczne w stanie
            self.assertEqual(self.js("POST", "/api/apex/ustawienia", {"dodatekUrlZew": "http://x.example"}, G)[0], 400)
            self.assertEqual(self.js("POST", "/api/apex/ustawienia", {"stacjaUrlZew": "https://x.example/a"}, G)[0], 400)
            self.assertEqual(self.js("POST", "/api/apex/ustawienia", {"dodatekUrlZew": "https://d.example/", "stacjaUrlZew": "https://s.example"}, G)[0], 200)
            st = self.js("GET", "/api/apex/stan", naglowki=G)[1]
            self.assertEqual((st["dodatek_url_zew"], st["stacja_url_zew"]), ("https://d.example", "https://s.example"))
            # adres agenta map (przycisk w GUI): walidacja i zapis
            self.assertEqual(self.js("POST", "/api/apex/ustawienia", {"agentMapUrl": "javascript:alert(1)"}, G)[0], 400)
            self.assertEqual(self.js("POST", "/api/apex/ustawienia", {"agentMapUrl": "http://u:p@x/a"}, G)[0], 400)
            self.assertEqual(self.js("POST", "/api/apex/ustawienia", {"agentMapUrl": "http://127.0.0.1:8091/apex-mapy"}, G)[0], 200)
            self.assertEqual(self.js("GET", "/api/apex/stan", naglowki=G)[1]["agent_map_url"], "http://127.0.0.1:8091/apex-mapy")
            # stan agenta map: jeden adres (agentMapUrl), status = adres + /status.json (od 1.4.12 bez osobnego adresu statusu)
            self.assertEqual(self.js("POST", "/api/apex/ustawienia", {"agentMapUrl": adres}, G)[0], 200)
            st = self.js("GET", "/api/apex/agent-status", naglowki=G)[1]
            self.assertEqual((st["ok"], st["pola"]), (True, [["etap", "czeka"], ["ostatnia_budowa", "2026-11-20"], ["postep", "0.5"]]))
            self.js("POST", "/api/apex/ustawienia", {"agentMapUrl": "http://127.0.0.1:1"}, G)
            self.assertFalse(self.js("GET", "/api/apex/agent-status", naglowki=G)[1]["ok"])
            # stary agentStatusUrl jest ignorowany i kasowany
            self.assertEqual(self.js("POST", "/api/apex/ustawienia", {"agentStatusUrl": "http://x/status.json"}, G)[0], 200)
            self.assertNotIn("agentStatusUrl", apex.A.ust())
            self.js("POST", "/api/apex/ustawienia", {"mapaUrl": "http://127.0.0.1:1"}, G)
            self.assertFalse(self.js("GET", "/api/apex/mapa", naglowki=G)[1]["ok"])
        finally:
            apex.EKIPA_URL = "http://127.0.0.1:8765"
            apex.A = stara
            srv.shutdown()
            obca.shutdown()

    def test_ustawienia_kopia_paliwo_dziennik(self):
        obca = ThreadingHTTPServer(("127.0.0.1", 0), Obca)
        threading.Thread(target=obca.serve_forever, daemon=True).start()
        stara = apex.A
        apex.otworz(tempfile.mkdtemp(prefix="apex-2-"))
        srv = ThreadingHTTPServer(("127.0.0.1", 0), S.H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.port = srv.server_port
        apex.PLACES_URL = "http://127.0.0.1:%d/places" % obca.server_port
        try:
            G = {"X-Sesja": self.js("POST", "/api/apex/pin", {"pin": "4821"})[1]["sesja"]}
            self.js("POST", "/api/apex/ustawienia", {"kluczApp": "generuj"}, G)
            K = {"X-Klucz": self.js("GET", "/api/apex/sekrety", naglowki=G)[1]["kluczApp"]}
            # ustawienia aplikacji trafiają do /config; złe pola odrzucone
            self.assertEqual(self.js("POST", "/api/apex/ustawienia-app", {"ustawienia": {"zla nazwa": "x"}}, G)[0], 400)
            self.assertEqual(self.js("POST", "/api/apex/ustawienia-app", {"ustawienia": {"zoom": 14, "tryb": "moto", "x": {"a": 1}}}, G)[0], 400)
            self.assertEqual(self.js("POST", "/api/apex/ustawienia-app", {"ustawienia": {"zoom": 14, "tryb": "moto"}}, G)[0], 200)
            c = self.js("GET", "/api/nav/apex/config", naglowki=K)[1]
            self.assertEqual((c["ustawienia"], c["paliwo"], c["tomtomKey"]), ({"zoom": 14, "tryb": "moto"}, False, ""))
            # kopia tras: zapis (JSON), odczyt najnowszej, limit 10, zły JSON
            self.assertEqual(self.zadaj("GET", "/api/nav/apex/kopia", naglowki=K)[0], 404)
            self.assertEqual(self.zadaj("POST", "/api/nav/apex/kopia", b"nie json", K)[0], 400)
            # puste kopie (null, {}, []) nie wypierają dobrych; promień nan odrzucony
            for pusta in (b"null", b"{}", b"[]"):
                self.assertEqual(self.zadaj("POST", "/api/nav/apex/kopia", pusta, K)[0], 400)
            for i in range(12):
                s, j = self.js("POST", "/api/nav/apex/kopia", json.dumps({"ulubione": [i]}).encode(), K)
                self.assertEqual(s, 200)
            s, h, t = self.zadaj("GET", "/api/nav/apex/kopia", naglowki=K)
            self.assertEqual((s, json.loads(t)), (200, {"ulubione": [11]}))
            self.assertLessEqual(len(self.js("GET", "/api/apex/stan", naglowki=G)[1]["kopie"]), 10)
            nazwa = self.js("GET", "/api/apex/stan", naglowki=G)[1]["kopie"][0]["plik"]
            self.assertEqual(self.zadaj("GET", "/api/apex/kopia/" + nazwa, naglowki=G)[0], 200)
            self.assertEqual(self.zadaj("GET", "/api/apex/kopia/..%2fustawienia.json", naglowki=G)[0], 404)
            # paliwo: bez klucza 409; z kluczem ceny z Google (bez cache), licznik i limit dobowy
            self.assertEqual(self.zadaj("GET", "/api/nav/apex/paliwo?lat=50.2&lon=19&r=10000", naglowki=K)[0], 409)
            self.js("POST", "/api/apex/ustawienia", {"googlePlacesKey": "gp-key", "placesLimitDobowy": 3}, G)
            self.assertTrue(self.js("GET", "/api/nav/apex/config", naglowki=K)[1]["paliwo"])
            self.assertEqual(self.zadaj("GET", "/api/nav/apex/paliwo?lat=x&lon=19", naglowki=K)[0], 400)
            self.assertEqual(self.zadaj("GET", "/api/nav/apex/paliwo?lat=50.2&lon=19&r=nan", naglowki=K)[0], 400)
            s, j = self.js("GET", "/api/nav/apex/paliwo?lat=50.2&lon=19&r=10000", naglowki=K)
            self.assertEqual(s, 200)
            self.assertEqual(j["stacje"][0]["ceny"], [{"typ": "DIESEL", "cena": 6.19, "waluta": "PLN", "czas": "2026-11-28T10:00:00Z"}])
            self.assertEqual((j["stacje"][1]["ceny"], j["zapytan_dzis"]), ([], 1))
            self.assertEqual(self.js("GET", "/api/apex/paliwo-test?lat=50.2&lon=19&r=10000", naglowki=G)[0], 200)
            self.js("GET", "/api/nav/apex/paliwo?lat=50.2&lon=19&r=10000", naglowki=K)
            self.assertEqual(self.zadaj("GET", "/api/nav/apex/paliwo?lat=50.2&lon=19&r=10000", naglowki=K)[0], 429)
            self.assertNotIn("gp-key", json.dumps(self.js("GET", "/api/apex/stan", naglowki=G)[1]))
            self.js("POST", "/api/apex/ustawienia", {"googlePlacesKey": "zly", "placesLimitDobowy": 50}, G)
            self.assertEqual(self.zadaj("GET", "/api/nav/apex/paliwo?lat=50.2&lon=19&r=10000", naglowki=K)[0], 502)  # zły klucz u Google (limit podniesiony)
            # podsumowanie dziennika dla Claude
            tekst = "\n".join(["ok %d" % i for i in range(300)] + ["E/Apex: Exception w MapView", "dalej"]).encode()
            plik = self.js("POST", "/api/nav/apex/log", tekst, dict(K, **{"User-Agent": "Apex/0.3.27"}))[1]["plik"]
            s, h, t = self.zadaj("GET", "/api/apex/dziennik/%s?claude=1" % plik, naglowki=G)
            self.assertEqual(s, 200)
            self.assertIn("błędów/wyjątków: 1", t.decode())
            self.assertIn("Exception w MapView", t.decode())
            self.assertLessEqual(len(t.decode()), 9400)
            # stan usług
            u = self.js("GET", "/api/apex/uslugi", naglowki=G)[1]
            self.assertEqual((u["ekipa"], u["mapa"]), (False, None))
        finally:
            apex.PLACES_URL = os.environ.get("STACJA_PLACES_URL", "https://places.googleapis.com/v1/places:searchNearby")
            apex.A = stara
            srv.shutdown()
            obca.shutdown()

    def test_mapa_na_stacji(self):
        import hashlib
        a = apex.A
        j = self.js("POST", "/api/apex/pin", {"pin": "4821"})[1] if not a.pin_ustawiony() else None
        if j is None:
            j = self.js("POST", "/api/apex/login", {"pin": "4821"})[1]
        G = {"X-Sesja": j["sesja"]}
        self.js("POST", "/api/apex/ustawienia", {"kluczApp": "generuj"}, G)
        K = {"X-Klucz": self.js("GET", "/api/apex/sekrety", naglowki=G)[1]["kluczApp"]}
        for sc in ("/api/nav/apex/manifest.json", "/api/nav/apex/map.zip"):
            self.assertEqual(self.zadaj("GET", sc)[0], 401)            # bez klucza
            self.assertEqual(self.zadaj("GET", sc, naglowki=K)[0], 404)  # klucz jest, mapy nie ma
        dane = bytes(range(256)) * 40
        open(os.path.join(a.mapa_kat, "map.zip"), "wb").write(dane)
        ma = {"sha256": hashlib.sha256(dane).hexdigest(), "bytes": len(dane), "unpackedBytes": 99999, "region": "Polska",
              "release": "mapa-polska-test", "built": "2026-11-28", "sekret": "nie ma wyjść"}
        json.dump(ma, open(os.path.join(a.mapa_kat, "manifest.json"), "w"))
        s, o = self.js("GET", "/api/nav/apex/manifest.json", naglowki=K)
        self.assertEqual((s, o["sha256"], o["bytes"], o["unpackedBytes"], o["url"]),
                         (200, ma["sha256"], len(dane), 99999, "/api/nav/apex/map.zip"))
        self.assertNotIn("sekret", o)
        s, h, t = self.zadaj("GET", "/api/nav/apex/map.zip", naglowki=K)
        self.assertEqual((s, t, h["Accept-Ranges"]), (200, dane, "bytes"))
        s, h, t = self.zadaj("GET", "/api/nav/apex/map.zip", naglowki=dict(K, Range="bytes=100-199"))
        self.assertEqual((s, t), (206, dane[100:200]))
        # tunel (nagłówek przekazania) = 403
        self.assertEqual(self.zadaj("GET", "/api/nav/apex/map.zip", naglowki=dict(K, **{"X-Forwarded-For": "1.2.3.4"}))[0], 403)
        # rozmiar pliku niezgodny z opisem = brak oferty (nie podajemy uciętej paczki)
        open(os.path.join(a.mapa_kat, "map.zip"), "ab").write(b"x")
        self.assertEqual(self.zadaj("GET", "/api/nav/apex/manifest.json", naglowki=K)[0], 404)
        # 1.4.15: powiaty.json (z katalogu) w sieci domowej: klucz, manifest z SHA, Range; rozmiar niezgodny = brak oferty
        for sc in ("/api/nav/apex/powiaty-manifest.json", "/api/nav/apex/powiaty.json"):
            self.assertEqual(self.zadaj("GET", sc)[0], 401)
            self.assertEqual(self.zadaj("GET", sc, naglowki=K)[0], 404)
        pw = b'{"type":"FeatureCollection","features":[]}' * 10
        open(os.path.join(a.mapa_kat, "powiaty.json"), "wb").write(pw)
        json.dump({"sha256": hashlib.sha256(pw).hexdigest(), "bytes": len(pw), "data": "2026-11-29", "liczba": 380}, open(os.path.join(a.mapa_kat, "powiaty.manifest.json"), "w"))
        s, o = self.js("GET", "/api/nav/apex/powiaty-manifest.json", naglowki=K)
        self.assertEqual((s, o["sha256"], o["liczba"], o["url"]), (200, hashlib.sha256(pw).hexdigest(), 380, "/api/nav/apex/powiaty.json"))
        self.assertEqual(self.zadaj("GET", "/api/nav/apex/powiaty.json", naglowki=K)[2], pw)
        self.assertEqual(self.zadaj("GET", "/api/nav/apex/powiaty.json", naglowki=dict(K, Range="bytes=2-5"))[:3:2], (206, pw[2:6]))
        open(os.path.join(a.mapa_kat, "powiaty.json"), "ab").write(b"x")
        self.assertEqual(self.zadaj("GET", "/api/nav/apex/powiaty.json", naglowki=K)[0], 404)
        for n in ("powiaty.json", "powiaty.manifest.json"):
            os.remove(os.path.join(a.mapa_kat, n))

    def test_koledzy_kod_zaproszenia_klucz_do_map_i_serwer_publiczny(self):
        import hashlib
        a = apex.A
        j = self.js("POST", "/api/apex/pin", {"pin": "4821"})[1] if not a.pin_ustawiony() else None
        if j is None:
            j = self.js("POST", "/api/apex/login", {"pin": "4821"})[1]
        G = {"X-Sesja": j["sesja"]}
        self.js("POST", "/api/apex/ustawienia", {"dodatekKlucz": "klucz-ekranu-test", "dodatekUrlZew": "https://dodatek.example",
                                                   "mapyUrlZew": "https://stacja.example.ts.net"}, G)
        self.assertEqual(self.zadaj("POST", "/api/apex/koledzy-dodaj", {"imie": "Paweł"})[0], 401)   # bez PIN-u
        self.assertEqual(self.js("POST", "/api/apex/koledzy-dodaj", {"imie": "  "}, G)[0], 400)
        s, d = self.js("POST", "/api/apex/koledzy-dodaj", {"imie": "Paweł"}, G)
        self.assertEqual(s, 200)
        kod, kid = d["kod"], d["id"]
        self.assertRegex(kod, r"^[A-Z2-9]{4}-[A-Z2-9]{4}$")
        s, d2 = self.js("POST", "/api/apex/koledzy-dodaj", {"imie": "Ola"}, G)
        s, lista = self.js("GET", "/api/apex/koledzy", naglowki=G)
        self.assertEqual([(k["imie"], k["stan"]) for k in lista["koledzy"]], [("Paweł", "oczekuje"), ("Ola", "oczekuje")])
        self.assertNotIn("hash", json.dumps(lista))
        self.assertNotIn(kod.replace("-", ""), open(os.path.join(a.kat, "koledzy.json")).read())   # na dysku tylko skróty
        pub = ThreadingHTTPServer(("127.0.0.1", 0), apex._MapyH)
        threading.Thread(target=pub.serve_forever, daemon=True).start()
        self.addCleanup(pub.shutdown)
        port = pub.server_port

        def pz(sc, naglowki=None, cialo=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            if cialo is None:
                c.request("GET", sc, headers=naglowki or {})
            else:
                c.request("POST", sc, body=json.dumps(cialo), headers=dict(naglowki or {}, **{"Content-Type": "application/json"}))
            r = c.getresponse()
            t = r.read()
            c.close()
            return r.status, t
        # 1.4.16: dodatek (zastępczy) rejestruje skróty OSOBNYCH kluczy kolegów; klucz ekranu Adriana nie wychodzi do kolegi
        zarejestrowane, odwolane = {}, []
        class Dodatek(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(h):
                dl = int(h.headers.get("Content-Length") or 0)
                c = json.loads(h.rfile.read(dl) or b"{}")
                if h.headers.get("X-Klucz") != "klucz-ekranu-test":
                    h.send_response(401); h.end_headers(); return
                if h.path == "/api/nav/kolega-dodaj":
                    zarejestrowane[c["id"]] = c["hash"]
                else:
                    odwolane.append(c["id"])
                b = b'{"ok": true}'
                h.send_response(200); h.send_header("Content-Length", str(len(b))); h.end_headers(); h.wfile.write(b)
        dod = dodatek_zastepczy.uruchom(Dodatek, "klucz-ekranu-test")
        self.addCleanup(lambda: self.assertEqual(dod.jawne, []))
        self.addCleanup(dod.shutdown)
        self.js("POST", "/api/apex/ustawienia", {"dodatekUrl": "http://127.0.0.1:%d" % dod.server_port}, G)
        # wymiana kodu w aplikacji: raz, z dowolnym zapisem kodu (małe litery, bez myślnika)
        s, t = pz("/m/join", cialo={"kod": "ZZZZ-ZZZZ"})
        self.assertEqual(s, 403)
        s, t = pz("/m/join", cialo={"kod": kod.lower().replace("-", " ")})
        o = json.loads(t)
        self.assertEqual((s, o["ok"], o["m"], o["aa"]), (200, True, "https://stacja.example.ts.net", "https://dodatek.example"))
        self.assertNotEqual(o["ak"], "klucz-ekranu-test")                                    # osobny klucz kolegi, nie wspólny klucz ekranu
        self.assertEqual(zarejestrowane, {kid: hashlib.sha256(o["ak"].encode()).hexdigest()})  # w dodatku tylko skrót, pod id kolegi
        self.assertEqual([k["trasy"] for k in self.js("GET", "/api/apex/koledzy", naglowki=G)[1]["koledzy"] if k["id"] == kid], ["osobny"])
        klucz = o["mk"]
        self.assertEqual(pz("/m/join", cialo={"kod": kod})[0], 403)                # kod zużyty
        self.assertEqual(self.js("GET", "/api/apex/koledzy", naglowki=G)[1]["koledzy"][0]["stan"], "aktywny")
        # publiczny serwer map: tylko dwa adresy GET, klucz kolegi
        K = {"X-Klucz-Map": klucz}
        self.assertEqual(pz("/m/manifest.json")[0], 401)
        self.assertEqual(pz("/m/manifest.json", {"X-Klucz-Map": "zly"})[0], 401)
        self.assertEqual(pz("/m/manifest.json", K)[0], 404)              # klucz jest, mapy nie ma
        dane = bytes(range(256)) * 40
        for n in ("map.zip", "manifest.json"):      # sprzątanie także po błędzie testu (inne testy zakładają brak mapy)
            self.addCleanup(lambda n=n: os.path.exists(os.path.join(a.mapa_kat, n)) and os.remove(os.path.join(a.mapa_kat, n)))
        open(os.path.join(a.mapa_kat, "map.zip"), "wb").write(dane)
        json.dump({"sha256": hashlib.sha256(dane).hexdigest(), "bytes": len(dane), "unpackedBytes": 9, "region": "Polska",
                   "release": "t", "built": "2026-11-29"}, open(os.path.join(a.mapa_kat, "manifest.json"), "w"))
        s, t = pz("/m/manifest.json", K)
        self.assertEqual((s, json.loads(t)["url"]), (200, "/m/map.zip"))
        self.assertEqual(pz("/m/map.zip", K), (200, dane))
        self.assertEqual(pz("/m/map.zip", dict(K, Range="bytes=100-199")), (206, dane[100:200]))
        for obce in ("/api/nav/apex/map.zip", "/api/apex/stan", "/", "/m/../apex/ustawienia.json"):
            self.assertEqual(pz(obce, K)[0], 404)                      # nic poza mapą nie wychodzi
        # 1.4.13: bez „Adresu map dla kolegów” mapy w ogóle nie wychodzą przez publiczny serwer (zostaje tylko /m/join)
        self.assertEqual(self.js("POST", "/api/apex/ustawienia", {"mapyUrlZew": ""}, G)[0], 200)
        self.assertEqual(pz("/m/map.zip", K)[0], 404)
        self.assertEqual(pz("/m/manifest.json", K)[0], 404)
        self.assertEqual(pz("/m/join", cialo={"kod": "ZZZZ-ZZZZ"})[0], 403)                 # wymiana kodu dalej działa
        self.assertEqual(self.js("POST", "/api/apex/ustawienia", {"mapyUrlZew": "https://stacja.example.ts.net"}, G)[0], 200)
        self.assertEqual(pz("/m/manifest.json", K)[0], 200)                                  # po przywróceniu adresu znów wystawia (manifest nie liczy się jako pobranie)
        pawel = [k for k in self.js("GET", "/api/apex/koledzy", naglowki=G)[1]["koledzy"] if k["id"] == kid][0]
        self.assertEqual(pawel["pobran"], 1)                           # drugi pobór był z Range od 100
        self.assertEqual(pawel["bajtow"], len(dane) + 100)
        # odwołanie działa od razu i tylko na tego kolegę
        self.assertEqual(self.js("POST", "/api/apex/koledzy-odwolaj", {"id": "nieistnieje"}, G)[0], 404)
        s_, od = self.js("POST", "/api/apex/koledzy-odwolaj", {"id": kid}, G)
        self.assertEqual((s_, od["ostrzezenie"]), (200, ""))
        self.assertEqual(odwolane, [kid])                                          # odwołanie dotarło do dodatku
        self.assertEqual(pz("/m/map.zip", K)[0], 401)
        o2 = json.loads(pz("/m/join", cialo={"kod": d2["kod"]})[1])
        self.assertEqual(pz("/m/map.zip", {"X-Klucz-Map": o2["mk"]})[0], 200)
        # kod odwołanego nie działa, wygasły też nie
        s, d3 = self.js("POST", "/api/apex/koledzy-dodaj", {"imie": "Kasia"}, G)
        self.js("POST", "/api/apex/koledzy-odwolaj", {"id": d3["id"]}, G)
        self.assertEqual(pz("/m/join", cialo={"kod": d3["kod"]})[0], 403)
        s, d4 = self.js("POST", "/api/apex/koledzy-dodaj", {"imie": "Tomek"}, G)
        lista = a._koledzy_czytaj()
        [k for k in lista if k["id"] == d4["id"]][0]["kod_do"] = time.time() - 1
        apex._zapisz_json(a._koledzy_plik(), lista, tajny=True)
        self.assertEqual(pz("/m/join", cialo={"kod": d4["kod"]})[0], 403)
        # zgadywanie kodów: po 10 błędach blokada (nawet prawidłowy kod czeka)
        a.bledne_kody = []
        s, d5 = self.js("POST", "/api/apex/koledzy-dodaj", {"imie": "Ewa"}, G)
        for _ in range(10):
            pz("/m/join", cialo={"kod": "AAAA-AAAA"})
        self.assertEqual(pz("/m/join", cialo={"kod": d5["kod"]})[0], 429)
        a.bledne_kody = []

    def test_blokada_pinu(self):
        a = apex.Apex(tempfile.mkdtemp(prefix="apex-pin-"))
        a.ustaw_pin("1234")
        for _ in range(3):
            with self.assertRaises(apex.BladApex):
                a.zaloguj("0000", "10.0.0.5")
        with self.assertRaises(apex.BladApex):
            a.zaloguj("0000", "10.0.0.5")
        with self.assertRaises(apex.BladApex) as e:
            a.zaloguj("1234", "10.0.0.5")   # po 4 błędach nawet dobry PIN czeka
        self.assertEqual(e.exception.kod, 429)
        self.assertTrue(a.zaloguj("1234", "10.0.0.6"))  # inny adres nie jest zablokowany


class MapaNaStacji(unittest.TestCase):
    """1.4.7: adres agenta map (domyślny, normalizacja) i pobranie opublikowanej mapy z katalogu na Stację."""

    @staticmethod
    def zip_z_mapa(rozmiar=3000):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w", zipfile.ZIP_STORED) as z:
            z.writestr("map.pmtiles", os.urandom(rozmiar))
            z.writestr("poi.json", "[]")
        return b.getvalue()

    def serwer(self, dane, katalog):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(h):
                if h.path == "/katalog.json":
                    cialo = json.dumps(katalog(h.server.server_port)).encode()
                    h.send_response(200); h.send_header("Content-Length", str(len(cialo))); h.end_headers(); h.wfile.write(cialo); return
                if h.path in dane:
                    d = dane[h.path]
                    h.send_response(200); h.send_header("Content-Length", str(len(d))); h.end_headers(); h.wfile.write(d); return
                h.send_response(404); h.end_headers()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        return srv

    def test_polecenia_nowego_api_agenta_i_ksztalt_pol(self):
        a = apex.Apex(tempfile.mkdtemp(prefix="apex-pp-"))
        wyslane = []
        a._agent_post = lambda sciezka, pola, tryb="api": wyslane.append((sciezka, dict(pola))) or "ok"      # 1.7: trzeci argument = rodzaj wymaganego potwierdzenia
        a.mapy_polecenie("parametr_ustaw", {"id": "ciekawe_prog", "wartosc": 35})
        self.assertEqual(("/akcja", {"op": "parametr_ustaw", "id": "ciekawe_prog", "wartosc": "35"}), wyslane[-1])
        a.mapy_polecenie("zadanie_uruchom", {"id": "ciekawe-miesiecznie", "potwierdzam": True, "ignorowane": 1})
        self.assertEqual({"op": "zadanie_uruchom", "id": "ciekawe-miesiecznie", "potwierdzam": "tak"}, wyslane[-1][1])
        a.mapy_polecenie("parametr_cofnij", {"wpis": "3"})
        self.assertEqual({"op": "parametr_cofnij", "wpis": "3"}, wyslane[-1][1])
        for op, pola in (("publikuj", {}), ("parametr_ustaw", {"id": "x; rm"}), ("parametr_cofnij", {"wpis": "abc"}), ("", {})):
            with self.assertRaises(apex.BladApex):
                a.mapy_polecenie(op, pola)
        a.mapy_akcja("ciekawe_zatwierdz", "", False)
        self.assertEqual({"op": "ciekawe_zatwierdz"}, wyslane[-1][1])

    def test_adres_agenta_domyslny_i_z_dopisanym_apex_mapy(self):
        a = apex.Apex(tempfile.mkdtemp(prefix="apex-ag-"))
        self.assertEqual(apex.AGENT_DOMYSLNY, a._agent_baza())
        for wpisany, oczekiwany in (("http://192.168.1.31:8091", "http://192.168.1.31:8091/apex-mapy"),
                                    ("http://192.168.1.31:8091/", "http://192.168.1.31:8091/apex-mapy"),
                                    ("http://mac:8091/apex-mapy/", "http://mac:8091/apex-mapy")):
            u = a.ust(); u["agentMapUrl"] = wpisany; a.zapisz_ust(u)
            self.assertEqual(oczekiwany, a._agent_baza(), wpisany)
        u = a.ust(); u["agentMapUrl"] = "ftp://x"; a.zapisz_ust(u)
        with self.assertRaises(apex.BladApex):
            a._agent_baza()

    def test_pobranie_mapy_z_katalogu_atomowo_i_z_sha(self):
        zip_ = self.zip_z_mapa()
        c1, c2 = zip_[:1700], zip_[1700:]
        sha = lambda b: __import__("hashlib").sha256(b).hexdigest()
        kat = lambda port: {"mapy": [{"id": "polska", "nazwa": "Polska", "data": "2026-11-30", "bytes": len(zip_), "sha256": sha(zip_),
                                      "url": "https://github.com/x/y/releases/download/mapa-polska-2026-11-30/apex-polska.zip",
                                      "czesci": [{"url": "https://x/c1", "bytes": len(c1), "sha256": sha(c1)}, {"url": "https://x/c2", "bytes": len(c2), "sha256": sha(c2)}]}]}
        srv = self.serwer({"/c1": c1, "/c2": c2}, kat)
        a = apex.Apex(tempfile.mkdtemp(prefix="apex-mp-"))
        orig = (apex.KATALOG_URL, urllib.request.urlopen)
        baza = "http://127.0.0.1:%d" % srv.server_port
        otworz = urllib.request.urlopen
        # katalog i części „z GitHuba” idą na lokalny serwer (adresy https w katalogu przepisane na lokalne)
        def przez(r, timeout=None):
            adres = r if isinstance(r, str) else r.full_url
            if adres == apex.KATALOG_URL:
                adres = baza + "/katalog.json"
            elif adres.startswith("https://x/"):
                adres = baza + "/" + adres.rsplit("/", 1)[1]
            return otworz(urllib.request.Request(adres, headers=({} if isinstance(r, str) else dict(r.header_items()))), timeout=timeout)
        apex.urllib.request.urlopen = przez
        self.addCleanup(lambda: setattr(apex.urllib.request, "urlopen", otworz))
        self.assertIsNone(a.mapa_oferta())
        self.assertIn("jest na Stacji", a.mapa_pobierz("polska"))
        o = a.mapa_oferta()
        self.assertEqual((sha(zip_), len(zip_), "Polska", "2026-11-30", "mapa-polska-2026-11-30"), (o["sha256"], o["bytes"], o["region"], o["built"], o["release"]))
        self.assertEqual("gotowa", a.mapa_na_stacji()["pobieranie"]["stan"])
        self.assertFalse(os.path.exists(os.path.join(a.mapa_kat, "map.zip.pobieranie")))
        self.assertIn("aktualna", a.mapa_pobierz("polska"))     # ta sama paczka: bez ponownego pobierania

    def test_zla_suma_czesci_nie_podmienia_mapy(self):
        zip_ = self.zip_z_mapa()
        sha = lambda b: __import__("hashlib").sha256(b).hexdigest()
        kat = lambda port: {"mapy": [{"id": "polska", "nazwa": "Polska", "data": "2026-11-30", "bytes": len(zip_), "sha256": sha(zip_),
                                      "url": "https://x/c1", "czesci": [{"url": "https://x/c1", "bytes": len(zip_), "sha256": sha(b"inne")}]}]}
        srv = self.serwer({"/c1": zip_}, kat)
        a = apex.Apex(tempfile.mkdtemp(prefix="apex-mz-"))
        otworz = urllib.request.urlopen
        baza = "http://127.0.0.1:%d" % srv.server_port
        def przez(r, timeout=None):
            adres = r if isinstance(r, str) else r.full_url
            adres = baza + "/katalog.json" if adres == apex.KATALOG_URL else baza + "/" + adres.rsplit("/", 1)[1]
            return otworz(urllib.request.Request(adres), timeout=timeout)
        apex.urllib.request.urlopen = przez
        self.addCleanup(lambda: setattr(apex.urllib.request, "urlopen", otworz))
        with self.assertRaises(apex.BladApex):
            a.mapa_pobierz("polska")
        self.assertIsNone(a.mapa_oferta())
        self.assertEqual("blad", a.mapa_na_stacji()["pobieranie"]["stan"])
        self.assertEqual([], [f for f in os.listdir(a.mapa_kat) if f.startswith("map.zip")])


class ZakladkaKoledzy(unittest.TestCase):
    """1.4.11: render() wracał z gałęzi „Koledzy” przed podpięciem przycisków (Nowy kod, Kopiuj, Odwołaj), więc nic nie działało;
    stary QR „Kod dla kolegi” (wspólny klucz dodatku) usunięty z karty Klucze."""
    HTML = open(os.path.join(HERE, "..", "stacja", "www", "apex.html"), encoding="utf-8").read()

    def test_galaz_koledzy_podpina_przyciski_przed_return(self):
        i = self.HTML.index('if(TAB==="koledzy"){')
        wiersz = self.HTML[i:self.HTML.index("\n", i)]
        self.assertIn("wiazKoledzy();return", wiersz)

    def test_przyciski_sa_w_wiazKoledzy_a_nie_w_ogonie_render(self):
        a = self.HTML.index("function wiazKoledzy(){")
        b = self.HTML.index("function widokKoledzow(){")
        fn = self.HTML[a:b]
        for fragment in ('on("#kolgen"', 'on("#kolkop"', 'on("#kolzamknij"', "[data-kodw]", "/api/apex/koledzy-dodaj", "/api/apex/koledzy-odwolaj"):
            self.assertIn(fragment, fn, fragment)
            self.assertEqual(1, self.HTML.count(fragment), fragment)        # podpięte tylko tu, nie też w ogonie render()

    def test_stary_qr_dla_kolegi_usuniety(self):
        for fragment in ("trescQRKolegi", 'id="qrk"', "Kod dla kolegi"):
            self.assertNotIn(fragment, self.HTML, fragment)
        self.assertIn("zakładka „Koledzy”", self.HTML)
        self.assertIn('id="qr"', self.HTML)            # QR kluczy Stacji dla własnego tabletu zostaje


class CoBudowane(unittest.TestCase):
    """1.4.17: karta „Budowa map” pokazuje, co zawiera trwająca budowa (profil, drzewa MB, wersja skryptów) z pola `budowa` w status.json agenta."""
    HTML = open(os.path.join(HERE, "..", "stacja", "www", "apex.html"), encoding="utf-8").read()

    def test_karta_pokazuje_pola_budowa(self):
        a = self.HTML.index("function budowaCo(c){")
        fn = self.HTML[a:self.HTML.index("function budowaKarta(){")]
        for fragment in ("skrypty_commit", "skrypty_ref", "drzewa_las_mb", "dodatki_wylaczone", "profil_zamrozony", "ciekawe", "c.poi", "c.budynki"):
            self.assertIn(fragment, fn, fragment)
        self.assertIn("if(g.budowa&&!mg)h+=`<details", self.HTML); self.assertIn("budowaCo(g.budowa)", self.HTML)   # tylko gdy agent podaje pole (budowa w toku); od mapgen 2 (6f587eb) nie dla generatora mapgen

    def test_stan_agenta_przechodzi_w_calosci(self):
        # mapy_stan przekazuje status.json agenta bez wycinania pól, więc „budowa” z agenta dociera do karty
        # 1.7: odczyt idzie przez _agent_get (bez przekierowań, z opisem błędu); sprawdzane zachowanie, nie linia kodu
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        stan = {"status": "buduje", "region": "polska", "budowa": {"budynki": "pelne"}, "pole_ktorego_stacja_nie_zna": [1, 2]}
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(h):
                c = json.dumps(stan).encode()
                h.send_response(200); h.send_header("Content-Length", str(len(c))); h.end_headers(); h.wfile.write(c)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        a = apex.Apex(tempfile.mkdtemp(prefix="apex-stan-"))
        u = a.ust(); u["agentMapUrl"] = "http://127.0.0.1:%d" % srv.server_port; a.zapisz_ust(u)
        self.assertEqual(stan, a.mapy_stan()["agent"])


class JedenAdresAgenta(unittest.TestCase):
    """1.4.12: jeden „Adres agenta map” zamiast dwóch (strona agenta i status.json)."""

    def test_baza_z_ustawienia_domyslna_i_z_dawnego_adresu_statusu(self):
        a = apex.Apex(tempfile.mkdtemp(prefix="apex-1ag-"))
        self.assertEqual(apex.AGENT_DOMYSLNY, a._agent_baza())
        u = a.ust(); u["agentStatusUrl"] = "http://192.168.1.31:8091/apex-mapy/status.json"; a.zapisz_ust(u)
        self.assertEqual("http://192.168.1.31:8091/apex-mapy", a._agent_baza())          # dawny adres statusu: baza bez /status.json
        u["agentMapUrl"] = "http://mac:8091"; a.zapisz_ust(u)
        self.assertEqual("http://mac:8091/apex-mapy", a._agent_baza())                    # nowy adres ma pierwszeństwo, dostaje /apex-mapy

    def test_strona_ma_jedno_pole_adresu_agenta(self):
        html = open(os.path.join(HERE, "..", "stacja", "www", "apex.html"), encoding="utf-8").read()
        self.assertIn('id="kam"', html)
        self.assertNotIn('id="kas"', html)
        self.assertNotIn("agent_status_url", html)
        self.assertNotIn('on("#zas"', html)


class KluczeTrasKolegow(unittest.TestCase):
    """1.4.16: osobny klucz do tras dla każdego kolegi, rejestrowany w dodatku; brak dodatku = kod nie jest zużyty;
    odwołanie czeka w kolejce, gdy dodatek nie odpowiada; stary kolega (wspólny klucz ekranu) jest oznaczony."""

    def _dodatek(self, dziala):
        zar, odw = {}, []
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(h):
                c = json.loads(h.rfile.read(int(h.headers.get("Content-Length") or 0)) or b"{}")
                if not dziala[0]:
                    h.send_response(503); h.end_headers(); return
                (zar.__setitem__(c["id"], c["hash"]) if h.path.endswith("dodaj") else odw.append(c["id"]))
                b = b"{}"
                h.send_response(200); h.send_header("Content-Length", "2"); h.end_headers(); h.wfile.write(b)
        srv = dodatek_zastepczy.uruchom(H, "kl")
        self.addCleanup(srv.shutdown)
        return srv, zar, odw

    def test_przeplyw_dodatek_nie_odpowiada_i_kolejka(self):
        dziala = [False]
        srv, zar, odw = self._dodatek(dziala)
        a = apex.Apex(tempfile.mkdtemp(prefix="apex-kt-"))
        u = a.ust(); u.update({"dodatekUrl": "http://127.0.0.1:%d" % srv.server_port, "dodatekUrlZew": "https://d.example", "dodatekKlucz": "kl"}); a.zapisz_ust(u)
        kid, kod = a.kolega_dodaj("Ola")
        with self.assertRaises(apex.BladApex) as e:
            a.kolega_wymien_kod(kod)
        self.assertEqual(e.exception.kod, 503)                                   # dodatek nie odpowiada
        self.assertEqual(a.koledzy()[0]["stan"], "oczekuje")                     # kod NIE zużyty
        dziala[0] = True
        u = a.ust(); u.update({"tomtomKey": "TT-SEKRET", "hereKey": "HE-SEKRET", "googlePlacesKey": "GO-SEKRET", "kluczApp": "APP-SEKRET"}); a.zapisz_ust(u)
        o = a.kolega_wymien_kod(kod)                                             # ten sam kod działa, gdy dodatek wróci
        # 28.12 (T8): kolega nie dostaje kluczy korków Adriana ani klucza aplikacji, którym Stacja je wydaje
        self.assertLessEqual(set(o), {"m", "mk", "a", "ak", "aa"})
        self.assertNotIn("SEKRET", json.dumps(o))
        self.assertIn(kid, zar)
        self.assertNotEqual(o["ak"], "kl")
        # odwołanie przy niedziałającym dodatku: ostrzeżenie i kolejka, potem ponowienie
        dziala[0] = False
        imie, ostrz = a.kolega_odwolaj(kid)
        self.assertEqual(imie, "Ola")
        self.assertIn("dodatek jeszcze działa", ostrz)
        self.assertEqual(a.koledzy()[0]["trasy"], "oczekuje")
        dziala[0] = True
        a.koledzy_ponow_odwolania()
        self.assertEqual((odw, a.koledzy()[0]["trasy"]), ([kid], "-"))

    def test_stary_kolega_ma_wspolny_klucz_i_brak_dodatku_nie_wydaje_klucza(self):
        a = apex.Apex(tempfile.mkdtemp(prefix="apex-kt2-"))
        # kolega sprzed 1.4.16: ma hash klucza do map, ale nie ma osobnego klucza do tras
        a._zapisz_koledzy = None
        import hashlib
        _zapisz = apex._zapisz_json
        _zapisz(a._koledzy_plik(), [{"id": "aaaa1111", "imie": "Paweł", "hash": hashlib.sha256(b"x").hexdigest(), "kod_hash": "", "kod_do": 0,
                                     "utworzony": "t", "ostatnio": "", "bajtow": 0, "pobran": 0, "odwolany": False}], tajny=True)
        self.assertEqual([(k["imie"], k["trasy"]) for k in a.koledzy()], [("Paweł", "wspólny")])
        # bez adresu dodatku w sieci domowej kolega dostaje tylko klucz do map (żadnego klucza do tras, w tym wspólnego)
        u = a.ust(); u.update({"dodatekUrlZew": "https://d.example", "dodatekKlucz": "kl"}); a.zapisz_ust(u)
        kid, kod = a.kolega_dodaj("Ola")
        o = a.kolega_wymien_kod(kod)
        self.assertNotIn("ak", o)
        self.assertNotIn("kl", o)   # klucz pola „kl” (klucz tras), nie podciąg losowego klucza map
        self.assertNotIn("kl", [v for v in o.values() if isinstance(v, str)])   # i wartość klucza dodatku nie wycieka

class PowiatyNaStacji(unittest.TestCase):
    """1.4.15: powiaty.json z katalogu (wpis „powiaty”) trafia na Stację i jest serwowany aplikacji w sieci domowej."""

    DANE = json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"teryt": "2469", "nazwa": "Katowice"}, "geometry": {"type": "Polygon", "coordinates": [[[19, 50], [19.1, 50], [19.1, 50.1], [19, 50]]]}},
        {"type": "Feature", "properties": {"teryt": "1465", "nazwa": "Warszawa"}, "geometry": {"type": "Polygon", "coordinates": [[[21, 52], [21.1, 52], [21.1, 52.1], [21, 52]]]}}]}).encode()

    def _serwer(self, dane, wpis):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(h):
                if h.path == "/katalog.json":
                    cialo = json.dumps({"mapy": [], "powiaty": wpis}).encode()
                elif h.path == "/powiaty.json":
                    cialo = dane
                else:
                    h.send_response(404); h.end_headers(); return
                h.send_response(200); h.send_header("Content-Length", str(len(cialo))); h.end_headers(); h.wfile.write(cialo)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        return srv

    def setUp(self):
        self._oryginalny_urlopen = urllib.request.urlopen
        self.addCleanup(lambda: setattr(apex.urllib.request, "urlopen", self._oryginalny_urlopen))

    def _podmien(self, srv):
        otworz = self._oryginalny_urlopen            # zawsze od oryginału (kolejne podmiany nie zagnieżdżają się)
        baza = "http://127.0.0.1:%d" % srv.server_port
        def przez(r, timeout=None):
            adres = r if isinstance(r, str) else r.full_url
            adres = baza + "/katalog.json" if adres == apex.KATALOG_URL else baza + "/" + adres.rsplit("/", 1)[1]
            return otworz(adres, timeout=timeout)
        apex.urllib.request.urlopen = przez

    def test_pobranie_z_sumami_i_oferta(self):
        sha = __import__("hashlib").sha256(self.DANE).hexdigest()
        wpis = {"url": "https://x/powiaty.json", "bytes": len(self.DANE), "sha256": sha, "data": "2026-11-29", "liczba": 2}
        self._podmien(self._serwer(self.DANE, wpis))
        a = apex.Apex(tempfile.mkdtemp(prefix="apex-pow-"))
        self.assertIsNone(a.powiaty_oferta())
        self.assertIn("są na Stacji", a.powiaty_pobierz())
        o = a.powiaty_oferta()
        self.assertEqual((o["sha256"], o["bytes"], o["liczba"], o["url"]), (sha, len(self.DANE), 2, "/api/nav/apex/powiaty.json"))
        self.assertIn("aktualne", a.powiaty_pobierz())
        self.assertEqual(self.DANE, open(os.path.join(a.mapa_kat, "powiaty.json"), "rb").read())
        self.assertEqual(o["sha256"], a.mapa_na_stacji()["powiaty"]["sha256"])

    def test_zla_suma_albo_ksztalt_nie_podmienia(self):
        sha = __import__("hashlib").sha256(self.DANE).hexdigest()
        a = apex.Apex(tempfile.mkdtemp(prefix="apex-pow2-"))
        self._podmien(self._serwer(self.DANE, {"url": "https://x/powiaty.json", "bytes": len(self.DANE), "sha256": "0" * 64}))
        with self.assertRaises(apex.BladApex):
            a.powiaty_pobierz()                                                  # zła suma
        zly = json.dumps({"type": "FeatureCollection", "features": [{"properties": {"teryt": "12"}}]}).encode()
        self._podmien(self._serwer(zly, {"url": "https://x/powiaty.json", "bytes": len(zly), "sha256": __import__("hashlib").sha256(zly).hexdigest()}))
        with self.assertRaises(apex.BladApex):
            a.powiaty_pobierz()                                                  # zły kształt (teryt nie ma 4 cyfr, brak nazwy)
        self.assertIsNone(a.powiaty_oferta())
        self.assertEqual("W katalogu nie ma wpisu „powiaty”.", (self._podmien(self._serwer(b"", None)) or a.powiaty_pobierz()))


if __name__ == "__main__":
    unittest.main()
