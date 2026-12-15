#!/usr/bin/env python3
"""Stacja 1.6: nowy wygląd (panel operatora). Pilnuje, że przebudowa strony nie zgubiła żadnej funkcji ani adresu API
i że strona nie sięga po zasoby z internetu. Makieta: tests/stacja_demo/build_demo.py."""
import os, re, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "stacja_demo"))
sys.path.insert(0, os.path.join(HERE, "..", "stacja"))
HTML = open(os.path.join(HERE, "..", "stacja", "www", "apex.html"), encoding="utf-8").read()

# identyfikatory przycisków i pól strony 1.5.2 (przed przebudową): każdy musi nadal istnieć
ID_1_5_2 = """apkon zgp ptest usz usw zek zmuz zdoz zdo zdod zam zmu bwg wyl zp zt zhe zk gk kpok kukr kkop pokt pokk
kap ktt khe kgp kgl pla plo pwyn kek kdu kdk kduz ksuz kmuz kam kmu npin plik vc vn wym pasek qr
bmzap bmbud bmwst bmods bmmapa bmpub bmpubtak bmpubnie hmtak hmnie uwodsw uwwsz mapaodsw kolimie kolgen kolkop kolzamknij pin blog""".split()
DATA_1_5_2 = "data-bz data-us data-kop data-pd data-pc data-pb data-udel data-uk data-uv data-bmw data-zop data-zad data-pp data-ppd data-ppc data-uz data-img data-kodw data-tab".split()
API_1_5_2 = """/api/apex/stan /api/apex/login /api/apex/pin /api/apex/ustawienia /api/apex/paliwo-test /api/apex/kopia/ /api/apex/z-dodatku
/api/apex/sekrety /api/apex/biezaca /api/apex/usun /api/apex/dziennik/ /api/apex/uslugi /api/apex/ustawienia-app /api/apex/uwaga-status
/api/apex/uwaga-plik/ /api/apex/uwagi /api/apex/mapy /api/apex/mapy-profil /api/apex/mapy-akcja /api/apex/mapy-polecenie /api/apex/mapa-pobierz
/api/apex/mapa /api/apex/agent-status /api/apex/koledzy /api/apex/koledzy-dodaj /api/apex/koledzy-odwolaj /api/apex/wgraj /api/stan /api/aktualizuj""".split()
OPERACJE = "buduj_wymus wznow wstrzymaj publikuj ciekawe_zatwierdz ciekawe_odrzuc zadanie_wylacz zadanie_wlacz zadanie_uruchom parametr_ustaw parametr_domyslny parametr_cofnij".split()


class NicNieZginelo(unittest.TestCase):
    def test_identyfikatory(self):
        for i in ID_1_5_2:
            self.assertTrue(re.search(r'id="%s"|sekPole\("%s"|pokazBtn\("%s"\)' % (i, i, i), HTML), i)

    def test_atrybuty_danych(self):
        for d in DATA_1_5_2:
            self.assertIn(d + '="', HTML, d)

    def test_adresy_api_i_operacje(self):
        for a in API_1_5_2:
            self.assertIn('"' + a, HTML, a)
        for o in OPERACJE:
            self.assertIn(o, HTML, o)

    def test_publikacja_wymaga_potwierdzenia(self):
        self.assertIn('{op:"publikuj",region:BMR,potwierdzam:true}', HTML)
        self.assertEqual(1, HTML.count('op:"publikuj"'))
        i = HTML.index('id="bmpubtak"')
        self.assertIn("BMP?", HTML[i - 400:i])                      # „Tak, opublikuj” dopiero po pierwszym kliknięciu


class Wyglad(unittest.TestCase):
    def test_cztery_obszary_i_ekrany(self):
        for e in ("stan", "tablet", "mapy", "zawartosc", "zrodla", "budowa", "wydania", "koledzy", "uwagi", "polaczenia", "uslugi", "aplikacja", "system"):
            self.assertIn('["%s",' % e, HTML, e)
        for n in ('"Stan"', '"Mapy"', '"Ekipa"', '"Ustawienia"'):
            self.assertIn(n, HTML)

    def test_bez_zasobow_z_internetu(self):
        for m in re.findall(r'(?:src|href)="(https?://[^"]+)"', HTML):
            self.fail("zasób z sieci: " + m)
        self.assertNotIn("@import", HTML)
        self.assertNotIn("fonts.googleapis", HTML)

    def test_brak_danych_nie_jest_zielony(self):
        # nieznany stan kontroli/źródła dostaje szary znacznik, nigdy „ok”
        i = HTML.index("const stan=x=>")
        self.assertIn('tg("",x?String(x):"brak danych")', HTML[i:i + 200])

    def test_motywy(self):
        for f in ("data-motyw=ciemny", "data-motyw=jasny", "prefers-color-scheme:dark", "#101820", "#1B2834", "#FFAC42"):
            self.assertIn(f, HTML, f)

    def test_makieta_sie_buduje(self):
        import build_demo
        d = build_demo.zbuduj()
        self.assertIn("MAKIETA", d)
        self.assertNotIn('<script src="/qrcode.js">', d)
        self.assertNotIn("__WARSTWY__", d)


class BramkaPublikacjiNaSerwerze(unittest.TestCase):
    """Stacja 1.6: bramkę wydania z status.json agenta egzekwuje serwer, nie tylko przycisk w przeglądarce."""

    def _a(self, status):
        import json, tempfile, threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import apex
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(h):
                if status is None or h.path != "/apex-mapy/status.json":
                    h.send_response(404); h.end_headers(); return
                c = json.dumps(status).encode()
                h.send_response(200); h.send_header("Content-Length", str(len(c))); h.end_headers(); h.wfile.write(c)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        a = apex.Apex(tempfile.mkdtemp(prefix="apex-bramka-"))
        u = a.ust(); u["agentMapUrl"] = "http://127.0.0.1:%d" % srv.server_port; a.zapisz_ust(u)
        wyslane = []
        a._agent_post = lambda sciezka, pola: wyslane.append(dict(pola)) or "ok"
        return a, wyslane, apex

    def test_zablokowana_bramka_odrzuca_publikacje(self):
        a, wyslane, apex = self._a({"status": "gotowa_do_publikacji", "bramka_publikacji": {"tryb": "publikacja", "dozwolone": False, "powody": ["brak podpisu", "konsument: nie_wykonano"]}})
        with self.assertRaises(apex.BladApex) as e:
            a.mapy_akcja("publikuj", "polska", True)
        self.assertEqual(409, e.exception.kod)
        self.assertIn("brak podpisu", str(e.exception))
        self.assertEqual([], wyslane)                                # do agenta nic nie poszło

    def test_dozwolona_bramka_przepuszcza_tylko_z_potwierdzeniem(self):
        a, wyslane, apex = self._a({"status": "gotowa_do_publikacji", "bramka_publikacji": {"tryb": "publikacja", "dozwolone": True, "powody": []}})
        with self.assertRaises(apex.BladApex):
            a.mapy_akcja("publikuj", "polska", False)
        a.mapy_akcja("publikuj", "polska", True)
        self.assertEqual("publikuj", wyslane[-1]["op"])

    def test_niezaliczona_bramka_z_listy_tez_blokuje(self):
        a, wyslane, apex = self._a({"status": "gotowa_do_publikacji", "bramki": [{"id": "generator", "stan": "ok"}, {"id": "dataset", "stan": "blad"}]})
        with self.assertRaises(apex.BladApex):
            a.mapy_akcja("publikuj", "polska", True)
        self.assertEqual([], wyslane)

    def test_brak_stanu_agenta_nie_publikuje_a_stary_agent_bez_bramki_tak(self):
        a, wyslane, apex = self._a(None)
        with self.assertRaises(apex.BladApex):
            a.mapy_akcja("publikuj", "polska", True)
        a, wyslane, apex = self._a({"status": "gotowa_do_publikacji"})
        a.mapy_akcja("publikuj", "polska", True)                      # zgodność wsteczna: agent bez pola bramka_publikacji
        self.assertEqual(1, len(wyslane))

    def test_inne_operacje_nie_zaleza_od_bramki(self):
        a, wyslane, apex = self._a({"status": "bezczynny", "bramka_publikacji": {"dozwolone": False, "powody": ["x"]}})
        a.mapy_akcja("wstrzymaj", "", False)
        a.mapy_akcja("buduj_wymus", "polska", False)
        self.assertEqual(["wstrzymaj", "buduj_wymus"], [w["op"] for w in wyslane])


class PodpisPaczki(unittest.TestCase):
    """Stacja 1.6.1: okno „Podpisz paczkę”; hasło tylko POST-em do agenta, nigdzie nie zostaje."""

    def _a(self, kod, tekst="ok"):
        import tempfile, threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import apex
        odebrane = []
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(h):
                odebrane.append((h.path, h.rfile.read(int(h.headers["Content-Length"])).decode()))
                c = ("<p>%s</p>" % tekst).encode()
                h.send_response(kod); h.send_header("Content-Length", str(len(c))); h.end_headers(); h.wfile.write(c)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        a = apex.Apex(tempfile.mkdtemp(prefix="apex-podpis-"))
        u = a.ust(); u["agentMapUrl"] = "http://127.0.0.1:%d" % srv.server_port; a.zapisz_ust(u)
        return a, odebrane, apex

    def test_sukces_wysyla_haslo_tylko_do_agenta(self):
        a, odebrane, apex = self._a(200, "Paczka podpisana.")
        self.assertIn("podpisana", a.mapy_podpisz("polska", "sekret-xyz"))
        self.assertEqual("/apex-mapy/akcja", odebrane[0][0])
        self.assertIn("op=podpisz", odebrane[0][1]); self.assertIn("haslo=sekret-xyz", odebrane[0][1])

    def test_zle_haslo_to_422_nie_401_i_bez_hasla_w_tresci(self):
        a, odebrane, apex = self._a(401, "zle haslo")
        with self.assertRaises(apex.BladApex) as e:
            a.mapy_podpisz("polska", "sekret-xyz")
        self.assertEqual(422, e.exception.kod); self.assertNotIn("sekret-xyz", str(e.exception))

    def test_zajety_i_brak_hasla(self):
        a, odebrane, apex = self._a(409, "zajety")
        with self.assertRaises(apex.BladApex) as e:
            a.mapy_podpisz("polska", "x")
        self.assertEqual(409, e.exception.kod)
        for h in ("", None, "a\nb"):
            with self.assertRaises(apex.BladApex):
                a.mapy_podpisz("polska", h)
        with self.assertRaises(apex.BladApex):
            a.mapy_podpisz("../x", "x")
        self.assertEqual(1, len(odebrane))

    def test_strona(self):
        self.assertIn("/api/apex/mapy-podpisz", HTML)
        self.assertIn('type="password" id="bhaslo" autocomplete="off"', HTML)
        self.assertRegex(HTML, r"czeka na podpis")
        i = HTML.index("function podpisKarta"); blok = HTML[i:HTML.index("function vWydania")]
        self.assertNotIn("localStorage", blok); self.assertNotIn("F[", blok)
        self.assertIn('el.value=""', HTML)


if __name__ == "__main__":
    unittest.main()
