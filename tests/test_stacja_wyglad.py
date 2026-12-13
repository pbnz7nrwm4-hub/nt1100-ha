#!/usr/bin/env python3
"""Stacja 1.6: nowy wygląd (panel operatora). Pilnuje, że przebudowa strony nie zgubiła żadnej funkcji ani adresu API
i że strona nie sięga po zasoby z internetu. Makieta: tests/stacja_demo/build_demo.py."""
import os, re, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "stacja_demo"))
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


if __name__ == "__main__":
    unittest.main()
