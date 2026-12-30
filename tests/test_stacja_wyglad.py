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
        for e in ("stan", "tablet", "mapy", "zawartosc", "zrodla", "budowa", "wydania", "koledzy", "planer", "uwagi", "polaczenia", "uslugi", "aplikacja", "system"):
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


class BudowaMapgen2(unittest.TestCase):
    """mapgen 2 (mapgen/KONTRAKT.md §3, §4, §7): ekran Budowa pokazuje 12 etapów, błąd z ogonem, dziennik, podpis; nowe polecenia."""
    KLUCZE = "kontrola_wstepna osm overture poi_snapshot graf_ir graf_emisja dem_wikipedia kafle rdzen ciekawe skladanie walidacja".split()

    def test_nowe_polecenia_na_liscie_serwera(self):
        import apex
        for op in ("budowa_zatrzymaj", "budowa_wznow", "podpisz"):
            self.assertIn(op, apex.Apex.POLECENIA_AGENTA, op)
            self.assertIn(op, HTML, op)

    def test_polecenia_trafiaja_do_agenta(self):
        import tempfile, apex
        a = apex.Apex(tempfile.mkdtemp(prefix="apex-mg-"))
        wyslane = []
        a._agent_post = lambda sciezka, pola, tryb="api": wyslane.append(dict(pola)) or "ok"
        a.mapy_polecenie("budowa_zatrzymaj", {})
        a.mapy_polecenie("budowa_wznow", {})
        self.assertEqual(["budowa_zatrzymaj", "budowa_wznow"], [w["op"] for w in wyslane])
        with self.assertRaises(apex.BladApex):
            a.mapy_polecenie("budowa_usun", {})

    def test_status_agenta_przechodzi_w_calosci(self):
        import json, tempfile, threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import apex
        st = {"status": "blad", "generator": "mapgen", "budowa": {"id": "x"}, "blad_szczegoly": {"etap": "graf_ir", "komunikat": "k", "ogon": ["a", "b"]},
              "dziennik_ogon": ["1", "2"], "podpis": {"stan": "czeka_na_haslo", "komunikat": "", "czas": "t"}}
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(h):
                c = json.dumps(st if h.path == "/apex-mapy/status.json" else {}).encode()
                h.send_response(200 if h.path == "/apex-mapy/status.json" else 404); h.send_header("Content-Length", str(len(c))); h.end_headers(); h.wfile.write(c)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        a = apex.Apex(tempfile.mkdtemp(prefix="apex-mg-"))
        u = a.ust(); u["agentMapUrl"] = "http://127.0.0.1:%d" % srv.server_port; a.zapisz_ust(u)
        ag = a.mapy_stan()["agent"]
        for k in ("budowa", "blad_szczegoly", "dziennik_ogon", "podpis"):
            self.assertEqual(st[k], ag[k], k)

    def test_odmowa_agenta_pokazuje_powod(self):
        """18.12: przy HTTP 409 Stacja pokazuje zdanie agenta, nie sam kod."""
        import tempfile, threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import apex
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(h):
                h.rfile.read(int(h.headers.get("Content-Length", "0")))
                c = "<meta charset=utf-8><h1>Mapy</h1><p><b>Nie ma zwalidowanej paczki do podpisania (najpierw zbuduj map&#281;).</b></p><p>reszta</p>".encode()
                h.send_response(409); h.send_header("Content-Length", str(len(c))); h.end_headers(); h.wfile.write(c)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        a = apex.Apex(tempfile.mkdtemp(prefix="apex-mg-"))
        u = a.ust(); u["agentMapUrl"] = "http://127.0.0.1:%d" % srv.server_port; a.zapisz_ust(u)
        with self.assertRaises(apex.BladApex) as cm:
            a.mapy_polecenie("podpisz", {})
        self.assertIn("Nie ma zwalidowanej paczki do podpisania (najpierw zbuduj mapę).", str(cm.exception))
        self.assertNotIn("<", str(cm.exception))

    def test_dwanascie_etapow_w_nazwach(self):
        i = HTML.index("const KROKI_MG=")
        blok = HTML[i:HTML.index("};", i)]
        for k in self.KLUCZE:
            self.assertIn(k + ":", blok, k)
        for k in ("silnik", "agent"):   # błąd poza etapami też ma nazwę po polsku
            self.assertIn(k + ':"', blok, k)
        self.assertIn("const KROKI=", HTML)
        # kilka braków z kontroli wstępnej: każdy w osobnym wierszu, po zabezpieczeniu tekstu
        self.assertIn('esc(d.komunikat).replace(/[:;] \\((\\d+)\\) /g', HTML)

    def test_przyciski_i_statusy(self):
        for f in ('id="bmbud"', 'id="bmwznow"', 'id="bmstop"', 'id="bmpodpis"', "Zbuduj mapę od zera", "Podpisz paczkę", "Zatrzymaj",
                  'czeka_na_podpis:"czeka na podpis"', 'zatrzymana:"zatrzymana"', 'zatrzymywanie:"zatrzymuje się"', "Na Macu czeka okienko z hasłem",
                  "bez zmian, pominięty", "Dziennik (ostatnie wiersze)", "ok. 4–5 godzin", 'op:"budowa_zatrzymaj"', 'op:"budowa_wznow"',
                  "files_sha256", "graph_generation_id"):
            self.assertIn(f, HTML, f)
        i = HTML.index('id="bmstop"')
        self.assertIn('g.status==="buduje"', HTML[i - 300:i + 200])             # Zatrzymaj tylko podczas budowy
        i = HTML.index('id="bmpodpis"')
        self.assertIn("mozePodpisac", HTML[i - 120:i])                           # Podpisz tylko gdy paczka czeka
        # tylko podpisano jest zielone; brak pola podpis nic nie rysuje
        self.assertEqual(1, HTML.count('class="msg ok"><b>Paczka podpisana.'))
        self.assertIn('if(!p||typeof p!=="object"||!p.stan||p.stan==="brak")return ""', HTML)

    def test_potwierdzenia(self):
        for op in ("budowa_zatrzymaj", "budowa_wznow", "podpisz"):
            i = HTML.index('op:"%s"' % op)
            self.assertIn("confirm(", HTML[i - 260:i], op)
        i = HTML.index('on("#bmbud"')
        self.assertIn("pobiera świeże dane OSM i Overture, trwa ok. 4–5 godzin", HTML[i:i + 700])

    def test_tekst_z_agenta_przez_esc(self):
        for nazwa in ("function bladMg", "function dziennikMg", "function podpisMg", "function postepMg", "function naglowekMg"):
            i = HTML.index(nazwa)
            j = HTML.find("\nfunction ", i + 10)
            self.assertNotRegex(HTML[i:j if j > 0 else i + 3000], r"innerHTML\s*=")
        i = HTML.index("function bladMg")
        blok = HTML[i:HTML.index("function dziennikMg")]
        self.assertIn("esc(d.komunikat)", blok)
        self.assertIn('esc(og.map(String).join("\\n"))', blok)
        self.assertIn("Array.isArray(d.ogon)", blok)
        blok = HTML[HTML.index("function dziennikMg"):HTML.index("function podpisMg")]
        self.assertIn('esc(d.map(String).join("\\n"))', blok)
        self.assertIn("Array.isArray(g.dziennik_ogon)", blok)
        blok = HTML[HTML.index("function podpisMg"):HTML.index("const MGOPIS")]
        for f in ("esc(p.komunikat)", "esc(f.slice(0,8))", "esc(f)", "esc(pk.graph_generation_id)", "esc(NASTEPNE(p.czas))"):
            self.assertIn(f, blok, f)
        blok = HTML[HTML.index("function postepMg"):HTML.index("function naglowekMg")]
        for f in ("esc(k.szczegol)", "esc(nazwaKr(k))", "esc(t)"):
            self.assertIn(f, blok, f)
        self.assertIn("Array.isArray(po&&po.kroki)", HTML)

    def test_skladnia_skryptu(self):
        import shutil, subprocess, tempfile
        if not shutil.which("node"):
            self.skipTest("brak node")
        import build_demo
        d = build_demo.zbuduj()
        for i, sk in enumerate(re.findall(r"<script>(.*?)</script>", d, re.S)):
            f = os.path.join(tempfile.mkdtemp(prefix="apex-js-"), "s%d.js" % i)
            open(f, "w", encoding="utf-8").write(sk)
            r = subprocess.run(["node", "--check", f], capture_output=True, text=True)
            self.assertEqual(0, r.returncode, r.stderr[:400])

    def test_postep_wysylki_odswieza_sie_czesto(self):
        """1.7.1 (MP14): podczas wysyłki na tablet ekran pyta agenta co ok. 20 s, w budowie co minutę, poza tym co 2 minuty."""
        import shutil, subprocess
        if not shutil.which("node"):
            self.skipTest("brak node")
        with open(os.path.join(HERE, "..", "stacja", "www", "apex.html"), encoding="utf-8") as f:
            h = f.read()
        f = re.search(r"^function coIleMapy\(g\)\{.*\}$", h, flags=re.M).group(0)
        self.assertIn("Date.now()-BMTS>coIleMapy(BM.agent)", h)
        r = subprocess.run(["node", "-e", f + ";console.log([{status:'bezczynny',tablet:{stan:'trwa'}},{status:'buduje'},{status:'bezczynny',tablet:{stan:'wyslano'}},null].map(coIleMapy).join())"],
                           capture_output=True, text=True)
        self.assertEqual("15000,60000,120000,120000", r.stdout.strip(), r.stderr)

    def test_scenariusze_makiety(self):
        import build_demo
        fx = open(os.path.join(HERE, "stacja_demo", "fixtures.js"), encoding="utf-8").read()
        for sc in ("mg_buduje", "mg_blad", "mg_zatrzymana", "mg_czeka_podpis", "mg_haslo", "mg_podpisano",
                   "mg_tablet", "mg_tablet_trwa", "mg_tablet_wyslano", "mg_tablet_blad"):
            self.assertIn(sc + ":", fx, sc)
            self.assertIn('value="%s"' % sc, fx, sc)
        self.assertNotIn("</script>", fx.replace("<\\/script>", ""))             # makieta jest wstawiana w <script>

    def test_przegladarka(self):
        import shutil, subprocess, tempfile
        if not shutil.which("node"):
            self.skipTest("brak node")
        if subprocess.run(["node", "-e", "require('playwright')"], capture_output=True).returncode != 0:
            self.skipTest("brak Playwright")
        import build_demo
        f = os.path.join(tempfile.mkdtemp(prefix="apex-demo-"), "makieta.html")
        open(f, "w", encoding="utf-8").write(build_demo.zbuduj())
        r = subprocess.run(["node", os.path.join(HERE, "stacja_demo", "sprawdz_przegladarka.js"), f], capture_output=True, text=True, timeout=300)
        if "browserType.launch" in r.stderr or "Executable doesn't exist" in r.stderr:
            self.skipTest("brak Chromium")
        self.assertEqual(0, r.returncode, r.stdout[-1500:] + r.stderr[-500:])


class BudowaMapgen2Etap2(unittest.TestCase):
    """mapgen/KONTRAKT.md §9.3: „Wyślij na tablet”, tabela „Budowy” z „Usuń”, wiersz „Dysk” z „Posprzątaj zasoby”, etykieta
    podpisanej paczki integration_only."""

    def _a(self):
        import tempfile, apex
        a = apex.Apex(tempfile.mkdtemp(prefix="apex-mg2-"))
        wyslane = []
        a._agent_post = lambda sciezka, pola: wyslane.append(dict(pola)) or "ok"
        return a, wyslane, apex

    def test_nowe_polecenia_na_liscie_serwera(self):
        import apex
        for op in ("tablet_wyslij", "budowa_usun", "zasoby_sprzataj"):
            self.assertIn(op, apex.Apex.POLECENIA_AGENTA, op)
            self.assertIn('op:"%s"' % op, HTML, op)

    def test_id_budowy_tylko_dla_budowa_usun(self):
        a, wyslane, apex = self._a()
        a.mapy_polecenie("budowa_usun", {"id": "20261218-093153", "potwierdzam": True})
        self.assertEqual({"op": "budowa_usun", "id": "20261218-093153", "potwierdzam": "tak"}, wyslane[-1])
        for zly in ("", "../20261218-093153", "20261218-09315", "20261218-093153x", "20261218-093153\n", "budowa_nocna",
                    "\u0662\u0660\u0662\u0666\u0661\u0662\u0661\u0668-\u0660\u0669\u0663\u0661\u0665\u0663", None):
            with self.assertRaises(apex.BladApex, msg=repr(zly)):
                a.mapy_polecenie("budowa_usun", {"id": zly, "potwierdzam": True})
        with self.assertRaises(apex.BladApex):                     # bez potwierdzenia
            a.mapy_polecenie("budowa_usun", {"id": "20261218-093153"})
        with self.assertRaises(apex.BladApex):                     # ID budowy nie przechodzi w innych poleceniach
            a.mapy_polecenie("zadanie_wlacz", {"id": "20261218-093153"})
        self.assertEqual(1, len(wyslane))
        a.mapy_polecenie("tablet_wyslij", {})
        a.mapy_polecenie("zasoby_sprzataj", {})
        a.mapy_polecenie("zasoby_sprzataj", {"potwierdzam": True})
        self.assertEqual([{"op": "tablet_wyslij"}, {"op": "zasoby_sprzataj"}, {"op": "zasoby_sprzataj", "potwierdzam": "tak"}], wyslane[1:])

    def test_wynik_na_sucho_od_agenta(self):
        import tempfile, threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import apex
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(h):
                h.rfile.read(int(h.headers.get("Content-Length", "0")))
                c = "<meta charset=utf-8><h1>Agent map</h1><p>Do zwolnienia 12.3 GB (2 pliki OSM, 1 wydanie Overture).</p><p>reszta</p>".encode()
                h.send_response(200); h.send_header("Content-Length", str(len(c))); h.end_headers(); h.wfile.write(c)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        a = apex.Apex(tempfile.mkdtemp(prefix="apex-mg2-"))
        u = a.ust(); u["agentMapUrl"] = "http://127.0.0.1:%d" % srv.server_port; a.zapisz_ust(u)
        odp = a.mapy_polecenie("zasoby_sprzataj", {})
        self.assertIn("Do zwolnienia 12.3 GB (2 pliki OSM, 1 wydanie Overture).", odp)
        self.assertNotIn("reszta", odp)

    # układ prawdziwej strony agenta (lokalne-ai apex_mapy_strona.strona): stały opis z <b> PRZED komunikatem, potem długi profil
    STRONA_AGENTA = ("<!doctype html><meta charset=utf-8><title>Mapy Apex</title><style>body{font:15px system-ui}</style><h2>Mapy Apex: budowa i publikacja</h2>"
                     "<p class=m>Agent buduje paczki map na Macu i <b>publikuje dopiero po twojej akceptacji</b>. Dokumentacja: dokumentacja/apex_mapy_i_ekipa.md. "
                     "<a href='/'>← panel</a> · zalogowany</p>%s<div class=c><p>Stan: <span class='g'>bezczynny</span></p>"
                     "<p><b>Postęp: 10%%</b> · krok <b>1 z 6</b></p></div><h3>Profil budowy: Polska (budynki: uproszczone)</h3><p>" + "Miejsca w paczce: Jedzenie. " * 20 + "</p>")

    def _agent_ze_strona(self, kod, komunikat_html, opoznienie=0.0):
        import tempfile, threading, time
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import apex
        strona = self.STRONA_AGENTA
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(h):
                h.rfile.read(int(h.headers.get("Content-Length", "0")))
                time.sleep(opoznienie)
                c = (strona % komunikat_html).encode()
                try:
                    h.send_response(kod); h.send_header("Content-Length", str(len(c))); h.end_headers(); h.wfile.write(c)
                except OSError:
                    pass
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        a = apex.Apex(tempfile.mkdtemp(prefix="apex-mg2-"))
        u = a.ust(); u["agentMapUrl"] = "http://127.0.0.1:%d" % srv.server_port; a.zapisz_ust(u)
        return a, apex

    def test_wynik_i_odmowa_z_prawdziwej_strony_agenta(self):
        """Przegląd 18.12: Stacja pokazywała początek strony agenta („Profil budowy…”) zamiast wyniku, a przy odmowie stały opis
        „publikuje dopiero po twojej akceptacji” zamiast powodu."""
        for forma in ("<p id=komunikat><b>%s</b></p>", "<p><b>%s</b></p>"):          # nowy i starszy agent
            for kod, kom, op, pola in ((200, "usunięto budowę 20261210-010000 (61,2 GB)", "budowa_usun", {"id": "20261210-010000", "potwierdzam": True}),
                                       (200, "Zwolniono 12,3 GB.", "zasoby_sprzataj", {"potwierdzam": True}),
                                       (200, "Do zwolnienia: 12,3 GB (4 plików). Uwagi: PBF nie sprzątam, bo nie wiem, których używa budowa: 20261218-093153: nieczytelne: etapy/osm.json", "zasoby_sprzataj", {}),
                                       (202, "Wysyłam paczkę na tablet w tle; postęp i wynik w Stacji.", "tablet_wyslij", {})):
                a, apex = self._agent_ze_strona(kod, forma % kom)
                self.assertEqual(kom, a.mapy_polecenie(op, pola), (forma, op))
            a, apex = self._agent_ze_strona(409, forma % "ODMOWA: 20261217-210000 to bieżąca paczka (biezaca.json): nie usuwam")
            with self.assertRaises(apex.BladApex) as e:
                a.mapy_polecenie("budowa_usun", {"id": "20261217-210000", "potwierdzam": True})
            self.assertIn("to bieżąca paczka", str(e.exception))
            self.assertNotIn("publikuje dopiero", str(e.exception))
        a, apex = self._agent_ze_strona(200, "<p id=komunikat><b>A &lt;b&gt; &amp; B</b></p>")      # tekst, nie znaczniki
        self.assertEqual("A <b> & B", a.mapy_polecenie("tablet_wyslij", {}))
        a, apex = self._agent_ze_strona(409, "")                                                  # odmowa bez komunikatu: nie zgadujemy
        with self.assertRaises(apex.BladApex) as e:
            a.mapy_polecenie("tablet_wyslij", {})
        self.assertNotIn("publikuje dopiero", str(e.exception))

    def test_usuwanie_i_sprzatanie_maja_dluzszy_limit_czasu(self):
        """Agent odpowiada na budowa_usun i zasoby_sprzataj (z potwierdzeniem) dopiero po skasowaniu; 10 s to za mało na ~100 GB."""
        import apex
        self.assertGreaterEqual(apex.Apex.AGENT_LIMIT_DLUGIE_S, 120)
        stare = (apex.Apex.AGENT_LIMIT_S, apex.Apex.AGENT_LIMIT_DLUGIE_S)
        self.addCleanup(lambda: (setattr(apex.Apex, "AGENT_LIMIT_S", stare[0]), setattr(apex.Apex, "AGENT_LIMIT_DLUGIE_S", stare[1])))
        apex.Apex.AGENT_LIMIT_S, apex.Apex.AGENT_LIMIT_DLUGIE_S = 0.2, 5
        a, _ = self._agent_ze_strona(200, "<p id=komunikat><b>gotowe</b></p>", opoznienie=0.6)
        self.assertEqual("gotowe", a.mapy_polecenie("budowa_usun", {"id": "20261210-010000", "potwierdzam": True}))
        self.assertEqual("gotowe", a.mapy_polecenie("zasoby_sprzataj", {"potwierdzam": True}))
        for op, pola in (("tablet_wyslij", {}), ("zasoby_sprzataj", {})):
            with self.assertRaises(apex.BladApex) as e:
                a.mapy_polecenie(op, pola)
            self.assertIn("nie odpowiada", str(e.exception))
        apex.Apex.AGENT_LIMIT_DLUGIE_S = 0.3
        with self.assertRaises(apex.BladApex) as e:
            a.mapy_polecenie("budowa_usun", {"id": "20261210-010000", "potwierdzam": True})
        self.assertIn("mogło zostać przyjęte", str(e.exception))

    def test_przyciski_i_potwierdzenia(self):
        for f in ('id="bmtablet"', "Wyślij na tablet", "Wysyłam na tablet…", "<h2>Budowy</h2>", "<span>Dysk</span>", 'id="bmsprzataj"',
                  "Posprzątaj zasoby", 'id="bmsprztak"', 'id="bmsprznie"', 'data-bmusun="', "podpisana, tylko na tablet",
                  "Paczka jest na tablecie.", "Wysyłka na tablet nie powiodła się."):
            self.assertIn(f, HTML, f)
        for op in ("tablet_wyslij", "budowa_usun"):
            i = HTML.index('op:"%s"' % op)
            self.assertIn("confirm(", HTML[i - 420:i], op)
        i = HTML.index('op:"budowa_usun"')
        self.assertIn('"Usunąć budowę "+id', HTML[i - 420:i])                 # potwierdzenie zawiera ID
        self.assertIn("ID_BUD.test(id)", HTML[i - 420:i])
        # sprzątanie: pierwszy krok bez potwierdzam (tylko liczy), z potwierdzam wyłącznie przycisk drugiego kroku
        self.assertEqual(1, HTML.count('{op:"zasoby_sprzataj",potwierdzam:true}'))
        i = HTML.index('{op:"zasoby_sprzataj",potwierdzam:true}')
        self.assertIn('on("#bmsprztak"', HTML[i - 120:i])
        self.assertIn('{op:"zasoby_sprzataj"}', HTML)
        # „Wyślij na tablet” tylko dla podpisanej paczki; „Usuń” tylko dla niebieżącej, nie trwającej, z poprawnym ID
        i = HTML.index('id="bmtablet"')
        self.assertIn("pk.podpisana===true?", HTML[i - 120:i])
        i = HTML.index('data-bmusun="')
        self.assertIn('x.biezaca===false&&x.stan!=="trwa"&&ID_BUD.test(id)', HTML[i - 200:i])
        # etykieta zamiast „gotowa do publikacji” dla podpisanej integration_only; publikacja się nie pokazuje
        self.assertIn('g.paczka.podpisana===true&&g.paczka.integration_only!==false', HTML)
        self.assertIn("&&!tylkoTablet(g),", HTML)
        self.assertEqual(3, HTML.count("esc(etykieta(g))"))

    def test_tekst_z_agenta_przez_esc_i_tablice(self):
        for nazwa, nast in (("function tabletMg", "const BST="), ("function budowyMg", "function dyskMg"), ("function dyskMg", "function budowyKarta")):
            blok = HTML[HTML.index(nazwa):HTML.index(nast)]
            self.assertNotRegex(blok, r"innerHTML\s*=")
        blok = HTML[HTML.index("function tabletMg"):HTML.index("const BST=")]
        for f in ("esc(t.komunikat)", "esc(t.plik)", "esc(t.tablet)", "esc(NASTEPNE(t.czas))", 't.stan==="wyslano"'):
            self.assertIn(f, blok, f)
        blok = HTML[HTML.index("function budowyMg"):HTML.index("function dyskMg")]
        for f in ("Array.isArray(g.budowy)", "esc(id", "esc(zr.osm", "esc(zr.overture", "esc(gbT(x.bytes))", 'x&&typeof x==="object"'):
            self.assertIn(f, blok, f)
        blok = HTML[HTML.index("function dyskMg"):HTML.index("function budowyKarta")]
        self.assertIn("esc(BMSPRZ)", blok)
        self.assertIn('const gbT=b=>{if(b===null||b===undefined||b==="")return "brak danych"', HTML)   # brak danych to nie 0 GB


class BramkaPublikacjiNaSerwerze(unittest.TestCase):
    """Stacja 1.6: bramkę wydania z status.json agenta egzekwuje serwer, nie tylko przycisk w przeglądarce.
    Stacja 1.7: bramka odmawia, gdy brak jawnej zgody (stan, region, dozwolone=true, suma paczki); szerzej w test_stacja_17.py."""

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
        a._agent_post = lambda sciezka, pola, tryb="api": wyslane.append(dict(pola)) or "ok"
        return a, wyslane, apex

    def test_zablokowana_bramka_odrzuca_publikacje(self):
        a, wyslane, apex = self._a({"status": "gotowa_do_publikacji", "region": "polska", "paczka": {"sha256": "ab" * 32}, "bramka_publikacji": {"tryb": "publikacja", "dozwolone": False, "powody": ["brak podpisu", "konsument: nie_wykonano"]}})
        with self.assertRaises(apex.BladApex) as e:
            a.mapy_akcja("publikuj", "polska", True)
        self.assertEqual(409, e.exception.kod)
        self.assertIn("brak podpisu", str(e.exception))
        self.assertEqual([], wyslane)                                # do agenta nic nie poszło

    def test_dozwolona_bramka_przepuszcza_tylko_z_potwierdzeniem(self):
        a, wyslane, apex = self._a({"status": "gotowa_do_publikacji", "region": "polska", "paczka": {"sha256": "ab" * 32}, "bramka_publikacji": {"tryb": "publikacja", "dozwolone": True, "powody": []}})
        with self.assertRaises(apex.BladApex):
            a.mapy_akcja("publikuj", "polska", False)
        a.mapy_akcja("publikuj", "polska", True)
        self.assertEqual(("publikuj", "ab" * 32), (wyslane[-1]["op"], wyslane[-1]["sha256"]))      # 1.7: Stacja podaje, którą paczkę zatwierdziła bramka

    def test_niezaliczona_bramka_z_listy_tez_blokuje(self):
        a, wyslane, apex = self._a({"status": "gotowa_do_publikacji", "region": "polska", "paczka": {"sha256": "ab" * 32}, "bramka_publikacji": {"dozwolone": True}, "bramki": [{"id": "generator", "stan": "ok"}, {"id": "dataset", "stan": "blad"}]})
        with self.assertRaises(apex.BladApex):
            a.mapy_akcja("publikuj", "polska", True)
        self.assertEqual([], wyslane)

    def test_brak_stanu_agenta_nie_publikuje_i_stary_agent_bez_bramki_tez_nie(self):
        a, wyslane, apex = self._a(None)
        with self.assertRaises(apex.BladApex):
            a.mapy_akcja("publikuj", "polska", True)
        a, wyslane, apex = self._a({"status": "gotowa_do_publikacji", "region": "polska", "paczka": {"sha256": "ab" * 32}})
        # ZMIANA KONTRAKTU 1.7 (świadoma, bezpieczeństwo przed zgodnością): do 1.6 agent bez pola bramka_publikacji publikował.
        # Brak wiarygodnego potwierdzenia gotowości = brak zgody, więc taki agent dostaje odmowę z opisem.
        with self.assertRaises(apex.BladApex) as e:
            a.mapy_akcja("publikuj", "polska", True)
        self.assertEqual(409, e.exception.kod)
        self.assertIn("bramka_publikacji", str(e.exception))
        self.assertEqual([], wyslane)

    def test_tryb_integracji_nie_publikuje(self):
        """§9.2: podpisana paczka integration_only jest tylko na tablet; bramka „integracja: dozwolone” nie otwiera publikacji."""
        a, wyslane, apex = self._a({"status": "gotowa_do_publikacji", "region": "polska", "paczka": {"sha256": "ab" * 32},      # 1.7: komplet pól, żeby odmowa wynikała z trybu
                                    "bramka_publikacji": {"tryb": "integracja", "dozwolone": True, "powody": []}})
        with self.assertRaises(apex.BladApex) as e:
            a.mapy_akcja("publikuj", "polska", True)
        self.assertIn("tylko integracja", str(e.exception))
        self.assertEqual([], wyslane)

    def test_inne_operacje_nie_zaleza_od_bramki(self):
        a, wyslane, apex = self._a({"status": "bezczynny", "bramka_publikacji": {"dozwolone": False, "powody": ["x"]}})
        a.mapy_akcja("wstrzymaj", "", False)
        a.mapy_akcja("buduj_wymus", "polska", False)
        self.assertEqual(["wstrzymaj", "buduj_wymus"], [w["op"] for w in wyslane])


if __name__ == "__main__":
    unittest.main()
