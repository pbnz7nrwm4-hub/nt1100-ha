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
