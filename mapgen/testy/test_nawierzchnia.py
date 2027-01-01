"""OF12 (31.12.2026): droga bez tagu surface w OSM to zwykła droga; OF14/OF16: plik przyspieszający trasy offline w paczce.
Uruchomienie z katalogu repozytorium: python3 -m unittest discover -s mapgen/testy -v"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
TU = os.path.dirname(os.path.abspath(__file__))
MAPGEN = os.path.dirname(TU)
sys.path[:0] = [MAPGEN, TU]

import pakiet  # noqa: E402
import pomoc  # noqa: E402
from etapy import skladanie  # noqa: E402
from silnik import BladEtapu  # noqa: E402

GRAF = os.path.join(MAPGEN, 'operator', 'graph')
PROBA = """import sys, json
sys.dont_write_bytecode = True
sys.path[:0] = [sys.argv[1] + '/generator', sys.argv[1] + '/reference'] + sys.argv[2:]
from osm_graph2 import surface, speed
def v(cls, **t):
    s = surface(t)
    return [s, speed(t, cls, s, 'forward')]
print(json.dumps([v(1), v(1, maxspeed='140'), v(4, maxspeed='90'), v(6), v(4, surface='gravel'), v(4, surface='ground'),
                  v(9, maxspeed='90'), v(1, surface='asphalt')]))
"""


class Nawierzchnia(unittest.TestCase):
    def test_brak_tagu_nie_zwalnia_zwyklej_drogi(self):
        for kod, reszta in (('code', []), ('durable/code', [os.path.join(GRAF, 'durable')])):
            r = subprocess.run([sys.executable, '-B', '-c', PROBA, os.path.join(GRAF, kod)] + reszta, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            w = json.loads(r.stdout)
            self.assertEqual(w[0], [3, 100], kod)              # autostrada bez tagu: dawniej 40
            self.assertEqual(w[1], [3, 126])
            self.assertEqual(w[2], [3, 81])
            self.assertEqual(w[3], [3, 30])
            self.assertEqual([w[4], w[5]], [[1, 40], [2, 40]])   # szuter i grunt dalej wolne
            self.assertEqual(w[6], [3, 40])                      # polna bez tagu też
            self.assertEqual(w[7], [0, 100])

    def test_sumy_kodu_operatora(self):
        with open(os.path.join(GRAF, 'PINS.json')) as f:
            for n, h in json.load(f)['code'].items():
                self.assertEqual(pakiet.sha_pliku(os.path.join(GRAF, n)), h, n)


PROBA_DOSTEP = """import sys, json
sys.dont_write_bytecode = True
sys.path[:0] = [sys.argv[1] + '/generator', sys.argv[1] + '/reference'] + sys.argv[2:]
import osm_graph2 as g
c = g.Compiler({}, {}, {}, {}, g.Conditions(1798671600, 1798671600 + 7 * 86400, 'Europe/Warsaw'))
print(json.dumps([[c.way_access(1, t, d)[0] for d in ('forward', 'backward')] for t in json.load(sys.stdin)]))
"""


class Dostep(unittest.TestCase):
    """OF13 (31.12.2026): kawałki zwykłych dróg zamknięte przez opis pasów albo ograniczeń; trasa do Wrocławia omijała przez nie A4 i była 13 min dłuższa."""
    PRZYPADKI = [
        # opis, tagi, [maska w przód, w tył]: 1 = samochód, 2 = motocykl
        ('A4 Gliwice: szerokość pasów', {'highway': 'motorway', 'oneway': 'yes', 'lanes': '4', 'maxwidth:lanes': '2|2|none|none', 'maxaxleload': '11.5'}, [3, 0]),
        ('Borowska: szerokość pasów', {'highway': 'tertiary', 'oneway': 'yes', 'lanes': '2', 'maxwidth:lanes': '2|none'}, [3, 0]),
        ('wszystkie pasy za wąskie dla auta', {'highway': 'tertiary', 'oneway': 'yes', 'lanes': '2', 'maxwidth:lanes': '2|2'}, [2, 0]),
        ('A4 pod wiaduktem bez znaku', {'highway': 'motorway', 'oneway': 'yes', 'maxheight': 'below_default'}, [3, 0]),
        ('to samo na podjeździe: dalej zamknięte', {'highway': 'service', 'maxheight': 'below_default'}, [0, 0]),
        ('brama w kamienicy bez znaku: dalej zamknięte', {'highway': 'residential', 'tunnel': 'building_passage', 'maxheight': 'below_default'}, [0, 0]),
        ('dopisek do limitu', {'highway': 'tertiary', 'maxweight': '8', 'maxweight:note': 'Nie dotyczy dojazdu do posesji'}, [3, 3]),
        ('nie dotyczy autobusów', {'highway': 'secondary', 'maxweight': '3.5', 'maxweight:except': 'psv'}, [3, 3]),
        ('nie dotyczy MPK', {'highway': 'primary', 'maxweight': '3.5', 'maxweight:conditional': 'no @ "MPK"'}, [3, 3]),
        ('Karkonoska: wyjątki od zakazu ciężarówek', {'highway': 'primary', 'oneway': 'yes', 'maxweight': '18', 'maxweight:conditional':
            'none @ (04:00-06:00,09:00-13:00,19:00-22:00); none @ permit; none @ marked'}, [3, 0]),
        ('nośność w godzinach', {'highway': 'secondary', 'maxweight:conditional': '25@ (12:00-18:00;21:00-8:00)'}, [3, 3]),
        ('nośność 2 t w godzinach: tylko motocykl', {'highway': 'secondary', 'maxweight:conditional': '2 @ (12:00-18:00)'}, [2, 2]),
        ('sam niski limit zostaje', {'highway': 'secondary', 'maxweight': '2', 'maxweight:conditional': 'none @ permit'}, [2, 2]),
        ('Wyścigowa: wysokość pasów', {'highway': 'secondary', 'lanes': '4', 'maxheight': '3.8', 'maxheight:lanes:forward': '3.8|3.3', 'maxheight:lanes:backward': '3.8|3.3'}, [3, 3]),
        ('jeden pas za niski dla auta', {'highway': 'secondary', 'maxheight:lanes:forward': '3.8|2.2'}, [2, 3]),
        ('Piłsudskiego: buspas', {'highway': 'tertiary', 'lanes': '4', 'access:lanes:forward': 'no|yes|no', 'bus:lanes:forward': 'designated|yes|no', 'access:lanes:backward': 'no|yes'}, [3, 3]),
        ('Małachowskiego: buspas bez kierunku', {'highway': 'tertiary', 'lanes': '4', 'access:lanes': 'no|yes', 'turn:lanes:forward': '|left;through'}, [3, 3]),
        ('Słowackiego: buspas z własną strzałką', {'highway': 'residential', 'access': 'yes', 'access:lanes': 'no|yes|yes', 'turn:lanes': 'left|left|right', 'oneway': 'yes'}, [3, 0]),
        ('ulica tylko dla autobusów', {'highway': 'tertiary', 'access:lanes': 'no|no', 'oneway': 'yes'}, [0, 0]),
        ('sam zakaz dla auta', {'highway': 'tertiary', 'oneway': 'yes', 'lanes': '3', 'motorcar:lanes': 'no|no', 'access:lanes': 'no|yes'}, [2, 0]),
        ('ruch wahadłowy', {'highway': 'secondary', 'oneway': 'alternating'}, [3, 3]),
        ('kierunek zmienny: dalej zamknięte', {'highway': 'secondary', 'oneway': 'reversible'}, [0, 0]),
        ('zakaz wjazdu', {'highway': 'secondary', 'access': 'no', 'maxwidth:lanes': '2|none', 'lanes': '2', 'oneway': 'yes'}, [0, 0]),
    ]

    def test_kostka_i_wezly_ktore_nie_sa_przeszkoda(self):
        for kod, reszta in (('code', []), ('durable/code', [os.path.join(GRAF, 'durable')])):
            r = subprocess.run([sys.executable, '-B', '-c', PROBA_KOSTKA, os.path.join(GRAF, kod)] + reszta, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            predkosci, flagi = json.loads(r.stdout)
            self.assertEqual(predkosci, [30, 30, 30, 45, 5, 60, 60], kod)   # bez znaku 30, ze znakiem 50 liczy sie znak, strefa zamieszkania dalej 5
            self.assertEqual(flagi, [[0], [0], [0], [128], [128]], kod)

    def test_niepelny_zakaz_skretu_nie_zamyka_drogi_ktora_biegnie_dalej(self):
        # Murckowska w Katowicach (DK86), relacja 9637955 „Na czas przebudowy”: zakaz w lewo bez „from”, a w tym miejscu nie ma skrzyżowania
        for kod, reszta in (('code', []), ('durable/code', [os.path.join(GRAF, 'durable')])):
            r = subprocess.run([sys.executable, '-B', '-c', PROBA_ZAKAZ, os.path.join(GRAF, kod)] + reszta, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            w = json.loads(r.stdout)
            self.assertIn('plain continuation', str(w[0]), kod)
            self.assertEqual(w[1:], [2, 1, 1, 1], kod)   # skrzyżowanie, środek drugiej drogi, pełny zakaz i nakaz: bez zmian

    def test_opis_pasow_i_ograniczen_nie_zamyka_drogi(self):
        for kod, reszta in (('code', []), ('durable/code', [os.path.join(GRAF, 'durable')])):
            r = subprocess.run([sys.executable, '-B', '-c', PROBA_DOSTEP, os.path.join(GRAF, kod)] + reszta, input=json.dumps([p[1] for p in self.PRZYPADKI]),
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            for (opis, _, chce), jest in zip(self.PRZYPADKI, json.loads(r.stdout)):
                self.assertEqual(jest, chce, '%s (%s)' % (opis, kod))


PROBA_ZAKAZ = """import sys, json
sys.dont_write_bytecode = True
sys.path[:0] = [sys.argv[1] + '/generator', sys.argv[1] + '/reference'] + sys.argv[2:]
import source_resolution as r
class C: pass
def licz(drogi, czlonkowie, zakaz):
    c = C()
    c.ways = {w: (refs, {'highway': 'primary'}) for w, refs in drogi.items()}
    c.nodes = {n: (0, 0) for refs in drogi.values() for n in refs}
    c.source_incident = {n: {w for w, refs in drogi.items() if n in refs} for n in c.nodes}
    try:
        return len(r.interpretations(c, czlonkowie, zakaz)[0])
    except r.Blocked as e:
        return e.reason
prosto = {1: [10, 11], 2: [11, 12]}
bez_from = [('node', 11, 'via'), ('way', 2, 'to')]
print(json.dumps([licz(prosto, bez_from, 'no_left_turn'), licz({**prosto, 3: [11, 13]}, bez_from, 'no_left_turn'),
                  licz({1: [10, 11], 2: [9, 11, 12]}, bez_from, 'no_left_turn'),
                  licz(prosto, [('way', 1, 'from')] + bez_from, 'no_left_turn'), licz(prosto, bez_from, 'only_straight_on')]))
"""


PROBA_KOSTKA = """import sys, json
sys.dont_write_bytecode = True
sys.path[:0] = [sys.argv[1] + '/generator', sys.argv[1] + '/reference'] + sys.argv[2:]
import osm_graph2 as g
def v(cls, **t):
    return g.speed(t, cls, g.surface(t), 'forward')
nodes = {1: (50000000, 19000000), 2: (50001000, 19000000), 3: (50002000, 19000000)}
flagi = []
for tag in ('toll_booth', 'entrance', 'cattle_grid', 'gate', 'lift_gate'):
    c = g.Compiler(nodes, {7: ([1, 2, 3], {'highway': 'primary'})}, {}, {2: {'barrier': tag, 'access': 'yes'}},
                   g.Conditions(1798671600, 1798671600 + 86400, 'Europe/Warsaw'))
    c.build_edges()
    flagi.append(sorted({e['flags'] & 128 for e in c.edges}))
print(json.dumps([[v(7, surface='paving_stones'), v(4, surface='sett'), v(5, surface='cobblestone:flattened'), v(4, surface='sett', maxspeed='50'),
                   v(10, surface='paving_stones'), v(4, surface='asphalt'), v(4)], flagi]))
"""


class _Ctx:
    def __init__(self, t):
        self.base, self.praca, self.paczka = t, os.path.join(t, 'praca'), os.path.join(t, 'paczka')
        self.params, self.dziennik = {}, []

    def log(self, t):
        self.dziennik.append(t)

    szczegol = log

    def sh(self, cmd, env=None, cwd=None):
        if subprocess.run(cmd).returncode:
            raise BladEtapu('polecenie nieudane')


class PlikPrzyspieszajacy(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.t = d.name
        self.ctx = _Ctx(self.t)
        lab = pomoc.pliki_lab()
        self.gid = json.loads(lab['offline-map/manifest.json'])['graph_generation_id']
        pomoc.zapisz_drzewo(self.ctx.praca, {'offline-map/manifest.json': lab['offline-map/manifest.json']})
        self.lab = pomoc.zrob_lab_zip(os.path.join(self.t, 'lab.zip'))
        self.nazwa = 'landmarks-%s-v2.apxalt' % self.gid[:16]

    def narzedzie(self, tresc):
        p = os.path.join(self.t, 'narzedzia', 'nt-altbuild')
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w') as f:
            f.write('#!/bin/sh\nfor o; do :; done\n' + tresc)
        os.chmod(p, 0o755)

    def test_plik_trafia_do_paczki(self):
        self.narzedzie('printf APXALT02dane > "$o"\n')
        kat, uwaga = skladanie.przyspieszenie(self.ctx)
        self.assertIsNone(uwaga)
        rap = pakiet.zloz(self.lab, self.ctx.paczka, 'ADRIAN-20261231-TEST-01', True, [kat])
        self.assertEqual(rap['extra_files'], [self.nazwa])

    def test_brak_albo_blad_narzedzia_to_uwaga_a_nie_koniec_budowy(self):
        kat, uwaga = skladanie.przyspieszenie(self.ctx)
        self.assertIsNone(kat)
        self.assertIn('nt-altbuild', uwaga)
        for zle in ('exit 1\n', 'printf ZLYPLIK1 > "$o"\n', 'exit 0\n'):
            self.narzedzie(zle)
            kat, uwaga = skladanie.przyspieszenie(self.ctx)
            self.assertIsNone(kat)
            self.assertTrue(uwaga)
            self.assertEqual(os.listdir(os.path.join(self.ctx.praca, 'przyspieszenie')), [])

    def test_gotowy_plik_operatora_ma_pierwszenstwo(self):
        self.narzedzie('exit 1\n')
        ed = os.path.join(self.t, 'extra')
        os.makedirs(ed)
        with open(os.path.join(ed, self.nazwa), 'wb') as f:
            f.write(b'APXALT02')
        self.ctx.params['extra_dir'] = ed
        self.assertEqual(skladanie.przyspieszenie(self.ctx), (None, None))


if __name__ == '__main__':
    unittest.main()
