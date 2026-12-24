"""Testy historii budów, usuwania budowy, sprzątania zasobów i rozmiarów (mapgen/porzadki.py, KONTRAKT.md p. 9.1, 9.2).
Najważniejsze: każda odmowa usuwania ma test, a nic poza wskazanym nie znika (dowiązania, cele dowiązań, prg/glyphs/dem/wiki).
Uruchomienie: python3 -m unittest discover -s mapgen/testy -v"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

sys.dont_write_bytecode = True
TU = os.path.dirname(os.path.abspath(__file__))
MAPGEN = os.path.dirname(TU)
sys.path[:0] = [MAPGEN, TU]

import porzadki  # noqa: E402
import silnik  # noqa: E402
import tablet  # noqa: E402

A, B, C = '20261210-010000', '20261217-210000', '20261218-093153'    # A stara (błąd), B bieżąca, C zatrzymana
SHA = {k: k * 64 for k in 'abcdef'}
STARE = time.time() - 3 * 24 * 3600


def jw(p, o):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w') as f:
        json.dump(o, f)


def plik(p, n=1000, mtime=None):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'wb') as f:
        f.write(b'x' * n)
    if mtime:
        os.utime(p, (mtime, mtime))
    return p


class Baza(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp(prefix='mapgen-porzadki-')
        self.addCleanup(shutil.rmtree, self.t, True)
        self.base = os.path.join(self.t, 'base')
        self.zas = os.path.join(self.base, 'zasoby')
        self.osm = os.path.join(self.zas, 'osm')
        self.ov = os.path.join(self.zas, 'overture')
        self.poza = os.path.join(self.t, 'poza')           # cele dowiązań: nic tu nie może zniknąć
        os.makedirs(self.poza)
        plik(os.path.join(self.poza, 'cenny.pbf'), 10)
        plik(os.path.join(self.poza, 'katalog', 'cenny.txt'), 10)
        # PBF: a (budowa A przez etapy/osm.json), b (bieżąca B przez build-inputs), c (nieużywany, stary), d (najnowszy)
        for i, k in enumerate('abcd'):
            p = plik(os.path.join(self.osm, 'poland-%s.osm.pbf' % (k * 16)), 1000 * (i + 1), mtime=STARE + i * 3600)
            jw(p + '.json', {'sha256': SHA[k], 'bytes': 1000 * (i + 1), 'replication_timestamp': '2026-12-0%d' % (i + 1)})
        os.symlink(os.path.join(self.poza, 'cenny.pbf'), os.path.join(self.osm, 'poland-%s.osm.pbf' % ('e' * 16)))
        plik(os.path.join(self.osm, 'notatki.txt'), 5, mtime=STARE)
        plik(os.path.join(self.osm, 'pobierane.osm.pbf.part'), 300, mtime=STARE)          # stary .part -> do usunięcia
        plik(os.path.join(self.osm, 'pobierane.osm.pbf.part.part.json'), 30, mtime=STARE)
        plik(os.path.join(self.osm, 'swiezy.osm.pbf.part'), 300)                           # świeży -> zostaje
        # Overture
        for r in ('2026-10-15.0', '2026-11-18.0', '2026-12-16.0'):
            plik(os.path.join(self.ov, r, 'bbox_1_2_3_4', 'overture-poland.geojsonseq'), 2000)
        plik(os.path.join(self.ov, '2026-11-18.0', 'bbox_1_2_3_4.niezgodny-123', 'x.geojsonseq'), 700, mtime=STARE)
        os.utime(os.path.join(self.ov, '2026-11-18.0', 'bbox_1_2_3_4.niezgodny-123'), (STARE, STARE))
        plik(os.path.join(self.ov, 'inne', 'x'), 5)
        os.symlink(os.path.join(self.poza, 'katalog'), os.path.join(self.ov, '2026-09-01.0'))
        # zasoby, których clean nie rusza
        for d in porzadki.NIE_RUSZAJ:
            plik(os.path.join(self.zas, d, 'stare.part'), 10, mtime=STARE)
        # budowy
        self.budowa(A, 'blad', osm={'stan': 'zrobiony', 'wynik': {'pbf': os.path.join(self.osm, 'poland-%s.osm.pbf' % ('a' * 16)),
                                                                   'sha256': SHA['a'], 'snapshot_date': '2026-12-01'}},
                    overture={'stan': 'zrobiony', 'wynik': {'release': '2026-12-16.0'}})
        self.budowa(B, 'zwalidowana', bi={'pbf_path': os.path.join(self.osm, 'poland-%s.osm.pbf' % ('b' * 16)), 'poland': {'sha256': SHA['b']},
                                          'overture_release': '2026-11-18.0', 'snapshot_date': '2026-12-02'})
        os.makedirs(os.path.join(self.base, 'budowy', B, 'praca', 'przebiegi'))
        jw(os.path.join(self.base, 'budowy', B, 'praca', 'przebiegi', 'overture.json'), {'release': '2026-11-18.0'})
        self.budowa(C, 'zatrzymana')
        jw(os.path.join(self.base, 'biezaca.json'), {'id': B, 'paczka': os.path.join(self.base, 'budowy', B, 'paczka', 'X.zip'),
                                                     'files_sha256': 'f' * 64, 'zrodla': {'osm': '2026-12-02', 'overture': '2026-11-18.0'}})
        # dowiązanie wewnątrz budowy A, wskazujące poza BASE: remove usuwa dowiązanie, nie cel
        os.symlink(os.path.join(self.poza, 'katalog'), os.path.join(self.base, 'budowy', A, 'praca', 'link-na-zewnatrz'))

    def budowa(self, id_, stan, osm=None, overture=None, bi=None):
        k = os.path.join(self.base, 'budowy', id_)
        jw(os.path.join(k, 'budowa.json'), {'id': id_, 'stan': stan, 'start': '%s-%s-%sT00:00:00Z' % (id_[:4], id_[4:6], id_[6:8])})
        plik(os.path.join(k, 'praca', 'duzy.bin'), 5000)
        if osm:
            jw(os.path.join(k, 'etapy', 'osm.json'), osm)
        if overture:
            jw(os.path.join(k, 'etapy', 'overture.json'), overture)
        if bi:
            jw(os.path.join(k, 'praca', 'build-inputs.json'), bi)
        return k

    def wszystko_poza(self):
        out = []
        for root, dirs, files in os.walk(self.poza):
            out += [os.path.join(root, f) for f in files]
        return sorted(out)

    def nazwy(self, w):
        return sorted(os.path.relpath(x['sciezka'], self.zas) for x in w['usuniete'])


OCZEKIWANE = sorted(['osm/poland-%s.osm.pbf' % ('c' * 16), 'osm/poland-%s.osm.pbf.json' % ('c' * 16), 'osm/pobierane.osm.pbf.part',
                     'osm/pobierane.osm.pbf.part.part.json', 'overture/2026-10-15.0', 'overture/2026-11-18.0/bbox_1_2_3_4.niezgodny-123'])


class TestSprzatanie(Baza):
    def test_na_sucho_niczego_nie_usuwa(self):
        przed = sorted(os.listdir(self.osm))
        kod, w = porzadki.sprzataj(self.base, na_sucho=True)
        self.assertEqual(kod, 0)
        self.assertEqual(self.nazwy(w), OCZEKIWANE)
        self.assertEqual(w['zwolniono_bytes'], sum(x['bytes'] for x in w['usuniete']))
        self.assertEqual(w['zwolniono_bytes'], 3000 + len(json.dumps({'sha256': SHA['c'], 'bytes': 3000, 'replication_timestamp': '2026-12-03'}))
                         + 300 + 30 + 2000 + 700)
        self.assertEqual(przed, sorted(os.listdir(self.osm)))
        self.assertTrue(any('poland-eeee' in u and 'nie jest zwykłym plikiem' in u for u in w['uwagi']), w['uwagi'])

    def test_sprzata_tylko_wskazane(self):
        kod, w = porzadki.sprzataj(self.base)
        self.assertEqual(kod, 0, w)
        self.assertEqual(self.nazwy(w), OCZEKIWANE)
        for x in OCZEKIWANE:
            self.assertFalse(os.path.lexists(os.path.join(self.zas, x)), x)
        zostaje = ['osm/poland-%s.osm.pbf' % (k * 16) for k in 'abde'] + ['osm/notatki.txt', 'osm/swiezy.osm.pbf.part',
                                                                          'overture/2026-11-18.0/bbox_1_2_3_4', 'overture/2026-12-16.0',
                                                                          'overture/inne/x', 'overture/2026-09-01.0']
        zostaje += ['%s/stare.part' % d for d in porzadki.NIE_RUSZAJ]
        for x in zostaje:
            self.assertTrue(os.path.lexists(os.path.join(self.zas, x)), x)
        self.assertEqual(self.wszystko_poza(), sorted([os.path.join(self.poza, 'cenny.pbf'), os.path.join(self.poza, 'katalog', 'cenny.txt')]))
        # drugie wywołanie: już nic do zrobienia
        self.assertEqual(porzadki.sprzataj(self.base)[1]['usuniete'], [])

    def test_biezaca_chroni_wydanie_i_date_osm(self):
        shutil.rmtree(os.path.join(self.base, 'budowy', B))       # budowa bieżąca zniknęła, biezaca.json został
        kod, w = porzadki.sprzataj(self.base, na_sucho=True)
        n = self.nazwy(w)
        self.assertNotIn('overture/2026-11-18.0', n)              # z biezaca.json zrodla.overture
        self.assertNotIn('osm/poland-%s.osm.pbf' % ('b' * 16), n)  # data OSM z biezaca.json = replication_timestamp z .json obok PBF

    def test_watpliwosc_wstrzymuje_rodzaj(self):
        jw(os.path.join(self.base, 'budowy', C, 'etapy', 'osm.json'), {'stan': 'zrobiony', 'wynik': {}})
        with open(os.path.join(self.base, 'budowy', C, 'praca', 'build-inputs.json'), 'w') as f:
            f.write('{zepsuty')
        kod, w = porzadki.sprzataj(self.base, na_sucho=True)
        self.assertFalse([x for x in self.nazwy(w) if x.startswith('osm/poland-') or x == 'overture/2026-10-15.0'])
        self.assertIn('osm/pobierane.osm.pbf.part', self.nazwy(w))     # *.part nie zależy od odwołań budów
        self.assertTrue(any('PBF nie sprzątam' in u for u in w['uwagi']))
        self.assertTrue(any('Overture nie sprzątam' in u for u in w['uwagi']))
        # katalog budowy bez budowa.json też jest wątpliwością
        os.remove(os.path.join(self.base, 'budowy', C, 'praca', 'build-inputs.json'))
        shutil.rmtree(os.path.join(self.base, 'budowy', C, 'etapy'))
        os.makedirs(os.path.join(self.base, 'budowy', '20261218-120000'))
        kod, w = porzadki.sprzataj(self.base, na_sucho=True)
        self.assertNotIn('osm/poland-%s.osm.pbf' % ('c' * 16), self.nazwy(w))

    def test_odmowa_gdy_trwa_budowa(self):
        b = silnik.Blokada(os.path.join(self.base, '.budowa.lock')).zajmij({'pid': 1, 'id': C})
        try:
            kod, w = porzadki.sprzataj(self.base)
            self.assertEqual(kod, 2)
            self.assertIn('trwa budowa', w['blad'])
            self.assertTrue(os.path.exists(os.path.join(self.osm, 'poland-%s.osm.pbf' % ('c' * 16))))
            self.assertEqual(porzadki.sprzataj(self.base, na_sucho=True)[0], 0)     # samo liczenie wolno
        finally:
            b.zwolnij()

    def test_zasoby_jako_dowiazanie(self):
        shutil.move(self.zas, os.path.join(self.poza, 'zasoby'))
        os.symlink(os.path.join(self.poza, 'zasoby'), self.zas)
        kod, w = porzadki.sprzataj(self.base)
        self.assertEqual(w['usuniete'], [])

    def test_bezpieczne_usun_odmawia(self):
        with self.assertRaises(porzadki.Odmowa):
            porzadki.bezpieczne_usun(os.path.join(self.osm, 'poland-%s.osm.pbf' % ('e' * 16)), self.zas)     # dowiązanie
        with self.assertRaises(porzadki.Odmowa):
            porzadki.bezpieczne_usun(os.path.join(self.zas, '..', 'budowy'), self.zas)                       # poza korzeniem
        with self.assertRaises(porzadki.Odmowa):
            porzadki.bezpieczne_usun(self.zas, self.zas)                                                     # sam korzeń
        with self.assertRaises(porzadki.Odmowa):
            porzadki.bezpieczne_usun(os.path.join(self.ov, '2026-09-01.0', 'cenny.txt'), self.zas)            # przez dowiązany katalog
        self.assertEqual(len(self.wszystko_poza()), 2)


class TestUsuwanieBudowy(Baza):
    def test_usuwa_budowe_bez_ruszania_celu_dowiazania(self):
        kod, kom, b = porzadki.usun_budowe(self.base, A)
        self.assertEqual(kod, 0, kom)
        self.assertGreater(b, 5000)
        self.assertFalse(os.path.exists(os.path.join(self.base, 'budowy', A)))
        self.assertEqual(sorted(os.listdir(os.path.join(self.base, 'budowy'))), [B, C])
        self.assertEqual(len(self.wszystko_poza()), 2)

    def odmowa(self, id_, tekst):
        przed = sorted(os.listdir(os.path.join(self.base, 'budowy')))
        kod, kom, _ = porzadki.usun_budowe(self.base, id_)
        self.assertEqual(kod, 2, kom)
        self.assertIn(tekst, kom)
        self.assertEqual(przed, sorted(os.listdir(os.path.join(self.base, 'budowy'))))
        self.assertEqual(len(self.wszystko_poza()), getattr(self, 'poza_n', 2))

    def test_odmowa_biezaca(self):
        self.odmowa(B, 'bieżąca paczka')

    def test_odmowa_trwajaca(self):
        bl = silnik.Blokada(os.path.join(self.base, '.budowa.lock')).zajmij({'pid': 1, 'id': C})
        try:
            self.odmowa(C, 'właśnie trwa')
            self.assertEqual(porzadki.usun_budowe(self.base, A)[0], 0)        # inna budowa w tym czasie: wolno
        finally:
            bl.zwolnij()

    def test_odmowa_gdy_nie_wiadomo_co_trwa(self):
        bl = silnik.Blokada(os.path.join(self.base, '.budowa.lock')).zajmij()
        try:
            self.odmowa(A, 'nie wiem, która trwa')
        finally:
            bl.zwolnij()

    def test_odmowa_wysylka(self):
        w = tablet.Blokada(os.path.join(self.base, '.wysylka.lock'))
        self.assertTrue(w.zajmij({'pid': 1, 'budowa': A}))
        try:
            self.odmowa(A, 'trwa wysyłka')
        finally:
            w.zwolnij()
        self.assertTrue(w.zajmij({'pid': 1, 'budowa': B}))
        try:
            self.assertEqual(porzadki.usun_budowe(self.base, A)[0], 0)
        finally:
            w.zwolnij()

    def test_odmowa_zly_id_i_wyjscie_poza(self):
        for zly in ('', '..', '../budowy', A + '/..', A + '/', '2026121-093153', '20261218-0931531', ' ' + A, A + '\n',
                    '٢٠٢٦١٢١٨-٠٩٣١٥٣', '/etc', None):
            self.odmowa(zly, 'identyfikator budowy')
        self.odmowa('20261201-000000', 'nie ma budowy')

    def test_odmowa_dowiazanie_poza(self):
        zew = os.path.join(self.poza, 'falszywa')
        plik(os.path.join(zew, 'budowa.json'), 2)
        os.symlink(zew, os.path.join(self.base, 'budowy', '20261201-000000'))
        self.poza_n = 3
        self.odmowa('20261201-000000', 'dowiązaniem')
        self.assertTrue(os.path.exists(os.path.join(zew, 'budowa.json')))

    def test_nieczytelna_biezaca(self):
        with open(os.path.join(self.base, 'biezaca.json'), 'w') as f:
            f.write('{')
        self.odmowa(A, 'nieczytelny')

    def test_katalog_w_toku_usuwania_nie_jest_budowa(self):
        k = os.path.join(self.base, 'budowy', '.usuwane-%s-1' % A)
        os.rename(os.path.join(self.base, 'budowy', A), k)
        self.assertEqual(silnik.lista_budow(self.base), [B, C])
        self.assertEqual(porzadki.lista_budow(self.base), [B, C])


class TestStanIRozmiary(Baza):
    def test_rozmiary_z_pamieci_podrecznej(self):
        licz = []
        stary = porzadki.rozmiar_drzewa
        porzadki.rozmiar_drzewa = lambda p: licz.append(p) or stary(p)
        self.addCleanup(setattr, porzadki, 'rozmiar_drzewa', stary)
        r = porzadki.rozmiary(self.base)
        self.assertEqual(sorted(r['budowy']), [A, B, C])
        self.assertTrue(os.path.isfile(os.path.join(self.base, '.rozmiary.json')))
        n = len(licz)
        for _ in range(5):
            self.assertEqual(porzadki.rozmiary(self.base)['budowy'], r['budowy'])
        self.assertEqual(len(licz), n)                                   # bez chodzenia po dysku przez 10 min
        porzadki.usun_budowe(self.base, A)
        self.assertEqual(sorted(porzadki.rozmiary(self.base)['budowy']), [B, C])
        # zbiór budów się zmienił -> w tle: teraz stary wynik, przeliczenie w wątku
        self.budowa('20261218-120000', 'zatrzymana')
        stare = porzadki.rozmiary(self.base, w_tle=True)
        self.assertEqual(sorted(stare['budowy']), [B, C])
        porzadki._watek['t'].join(10)
        self.assertIn('20261218-120000', porzadki.rozmiary(self.base)['budowy'])

    def test_pola_stanu(self):
        d = silnik.renderuj_stan(self.base)
        self.assertEqual([b['id'] for b in d['budowy']], [C, B, A])          # najnowsze pierwsze
        bb = {b['id']: b for b in d['budowy']}
        self.assertEqual((bb[A]['stan'], bb[B]['stan'], bb[C]['stan']), ('blad', 'zrobiona', 'zatrzymana'))
        self.assertTrue(bb[B]['biezaca'] and not bb[A]['biezaca'])
        self.assertFalse(bb[B]['podpisana'])
        self.assertEqual(bb[B]['zrodla'], {'osm': '2026-12-02', 'overture': '2026-11-18.0'})
        self.assertEqual(bb[A]['zrodla'], {'osm': '2026-12-01', 'overture': '2026-12-16.0'})
        self.assertGreater(bb[A]['bytes'], 5000)
        for b in d['budowy']:
            for k in ('id', 'stan', 'start', 'koniec', 'bytes', 'biezaca', 'podpisana', 'zrodla', 'files_sha256', 'graph_generation_id'):
                self.assertIn(k, b)
        for k in ('wolne_bytes', 'budowy_bytes', 'zasoby_bytes', 'do_zwolnienia_bytes'):
            self.assertIsInstance(d['dysk'][k], int, k)
        self.assertEqual(d['dysk']['budowy_bytes'], sum(b['bytes'] for b in d['budowy']))
        self.assertEqual(d['dysk']['do_zwolnienia_bytes'], porzadki.plan_sprzatania(self.base)['zwolniono_bytes'])
        self.assertEqual(d['tablet']['stan'], 'brak')
        # budowa „buduje” z blokadą = trwa, bez blokady = zatrzymana (przerwana)
        jw(os.path.join(self.base, 'budowy', C, 'budowa.json'), {'id': C, 'stan': 'buduje'})
        self.assertEqual({b['id']: b['stan'] for b in silnik.renderuj_stan(self.base)['budowy']}[C], 'zatrzymana')
        bl = silnik.Blokada(os.path.join(self.base, '.budowa.lock')).zajmij({'pid': 1, 'id': C})
        try:
            self.assertEqual({b['id']: b['stan'] for b in silnik.renderuj_stan(self.base)['budowy']}[C], 'trwa')
        finally:
            bl.zwolnij()

    def test_najwyzej_dziesiec_budow(self):
        for i in range(10):
            self.budowa('20261219-0000%02d' % i, 'blad')
        d = silnik.renderuj_stan(self.base)
        self.assertEqual(len(d['budowy']), 10)
        self.assertEqual(d['budowy'][0]['id'], '20261219-000009')


class TestPolecenia(Baza):
    def run_(self, *args):
        e = dict(os.environ, MAPGEN_BASE=self.base, PYTHONDONTWRITEBYTECODE='1')
        r = subprocess.run([sys.executable, os.path.join(MAPGEN, 'mapgen.py')] + list(args), env=e, capture_output=True, timeout=120)
        return r.returncode, r.stdout.decode('utf-8', 'replace') + r.stderr.decode('utf-8', 'replace')

    def test_list_remove_clean(self):
        kod, out = self.run_('list')
        self.assertEqual(kod, 0, out)
        L = json.loads(out)
        self.assertEqual([x['id'] for x in L], [C, B, A])
        x = {b['id']: b for b in L}[B]
        self.assertEqual((x['stan'], x['stan_stacji'], x['biezaca']), ('zwalidowana', 'zrobiona', True))
        for k in ('rozmiar', 'bytes', 'podpisana', 'katalog', 'zrodla', 'start', 'koniec'):
            self.assertIn(k, x)
        kod, out = self.run_('remove', B)
        self.assertEqual(kod, 2, out)
        self.assertIn('bieżąca', out)
        kod, out = self.run_('remove', '../' + A)
        self.assertEqual(kod, 2, out)
        kod, out = self.run_('remove', A)
        self.assertEqual(kod, 0, out)
        self.assertFalse(os.path.exists(os.path.join(self.base, 'budowy', A)))
        with open(os.path.join(self.base, 'stan.json')) as f:
            self.assertEqual([b['id'] for b in json.load(f)['budowy']], [C, B])
        kod, out = self.run_('clean', '--na-sucho')
        self.assertEqual(kod, 0, out)
        w = json.loads(out)
        self.assertEqual(set(w), {'usuniete', 'zwolniono_bytes', 'uwagi'})
        self.assertTrue(os.path.exists(w['usuniete'][0]['sciezka']))
        kod, out = self.run_('clean')
        self.assertEqual(kod, 0, out)
        self.assertEqual(json.loads(out)['zwolniono_bytes'], w['zwolniono_bytes'])
        self.assertIn('osm/poland-%s.osm.pbf' % ('a' * 16), self.nazwy(w))      # PBF usuniętej budowy A już bez odwołania
        self.assertEqual(len(self.wszystko_poza()), 2)
        self.assertFalse(os.path.exists(os.path.join(MAPGEN, '__pycache__')))


def martwy_pid():
    p = subprocess.Popen([sys.executable, '-c', 'pass'])
    p.wait()
    return p.pid


class TestPoPrzegladzie(Baza):
    """Przegląd niezależny 18.12 (etap 2): dziury w bezpieczeństwie usuwania i resztki po przerwanym `remove`."""

    def resztka(self, id_, pid):
        k = os.path.join(self.base, 'budowy', '.usuwane-%s-%d' % (id_, pid))
        os.rename(os.path.join(self.base, 'budowy', id_), k)
        return k

    def test_resztka_po_przerwanym_remove_jest_liczona_i_sprzatana(self):
        k = self.resztka(A, martwy_pid())
        kod, w = porzadki.sprzataj(self.base, na_sucho=True)
        self.assertEqual(kod, 0)
        self.assertIn(k, [x['sciezka'] for x in w['usuniete']])
        self.assertGreater([x['bytes'] for x in w['usuniete'] if x['sciezka'] == k][0], 5000)
        self.assertEqual(w['zwolniono_bytes'], sum(x['bytes'] for x in w['usuniete']))
        self.assertTrue(os.path.isdir(k))                                      # na sucho nic nie znika
        self.assertGreater(porzadki.rozmiary(self.base, wymus=True)['do_zwolnienia_bytes'], 5000 + 6030)   # widać w stan.json (dysk)
        kod, w = porzadki.sprzataj(self.base)
        self.assertEqual(kod, 0, w)
        self.assertIn(k, [x['sciezka'] for x in w['usuniete']])
        self.assertFalse(os.path.lexists(k))
        self.assertEqual(sorted(os.listdir(os.path.join(self.base, 'budowy'))), [B, C])
        self.assertEqual(len(self.wszystko_poza()), 2)                         # dowiązanie w środku A: cel został

    def test_resztka_zywego_procesu_i_dowiazanie_zostaja(self):
        k = self.resztka(A, os.getppid())                                      # `remove` innego, żywego procesu jeszcze kasuje
        zew = os.path.join(self.base, 'budowy', '.usuwane-%s-%d' % (C, martwy_pid()))
        os.symlink(os.path.join(self.poza, 'katalog'), zew)
        self.assertEqual(porzadki.niedokonczone_usuwanie(self.base), [])
        kod, w = porzadki.sprzataj(self.base)
        self.assertTrue(os.path.isdir(k))
        self.assertTrue(os.path.islink(zew))
        self.assertEqual(len(self.wszystko_poza()), 2)

    def test_remove_dokancza_wczesniejsze_przerwane(self):
        k = self.resztka(A, martwy_pid())
        self.assertEqual(porzadki.usun_budowe(self.base, C)[0], 0)
        self.assertFalse(os.path.lexists(k))
        self.assertEqual(sorted(os.listdir(os.path.join(self.base, 'budowy'))), [B])

    def test_odmowa_gdy_paczka_biezacej_lezy_w_usuwanej_budowie(self):
        bz = silnik.biezaca(self.base)
        bz['paczka'] = os.path.join(self.base, 'budowy', A, 'paczka', 'X.zip')    # id wskazuje B, paczka leży w A
        jw(os.path.join(self.base, 'biezaca.json'), bz)
        kod, kom, _ = porzadki.usun_budowe(self.base, A)
        self.assertEqual(kod, 2, kom)
        self.assertIn('bieżąca paczka', kom)
        self.assertTrue(os.path.isdir(os.path.join(self.base, 'budowy', A)))

    def test_odmowa_gdy_biezaca_bez_czytelnego_id(self):
        for zly in ({}, {'id': 20261217}, {'id': None, 'paczka': ''}, {'id': B + '\n'}):
            jw(os.path.join(self.base, 'biezaca.json'), zly)
            for b in (A, B, C):
                kod, kom, _ = porzadki.usun_budowe(self.base, b)
                self.assertEqual(kod, 2, (zly, b, kom))
            self.assertEqual(sorted(os.listdir(os.path.join(self.base, 'budowy'))), [A, B, C])

    def test_niedostepny_katalog_budow_wstrzymuje_sprzatanie(self):
        # budowy na zewnętrznym dysku przez dowiązanie; dysk odłączony = dowiązanie donikąd, a nie „nie ma żadnych budów”
        os.remove(os.path.join(self.base, 'biezaca.json'))
        os.rename(os.path.join(self.base, 'budowy'), os.path.join(self.t, 'dysk-zewnetrzny'))
        os.symlink(os.path.join(self.t, 'odlaczony'), os.path.join(self.base, 'budowy'))
        kod, w = porzadki.sprzataj(self.base)
        n = self.nazwy(w)
        self.assertFalse([x for x in n if x.startswith('osm/poland-') or x in ('overture/2026-10-15.0', 'overture/2026-11-18.0')], n)
        self.assertTrue(any('PBF nie sprzątam' in u for u in w['uwagi']), w['uwagi'])
        for k in 'abcd':
            self.assertTrue(os.path.exists(os.path.join(self.osm, 'poland-%s.osm.pbf' % (k * 16))))

    def test_katalog_budowy_o_innej_nazwie_chroni_swoje_zasoby(self):
        os.rename(os.path.join(self.base, 'budowy', A), os.path.join(self.base, 'budowy', A + '-kopia'))
        kod, w = porzadki.sprzataj(self.base, na_sucho=True)
        self.assertNotIn('osm/poland-%s.osm.pbf' % ('a' * 16), self.nazwy(w))
        self.assertIn('osm/poland-%s.osm.pbf' % ('c' * 16), self.nazwy(w))

    def test_sprawdzanie_blokady_nie_psuje_startu_budowy(self):
        # kto_buduje() trzyma blokadę współdzieloną przez ułamek sekundy; zajmij() nie może wtedy zgłosić „budowa już trwa”
        import fcntl
        import threading
        p = os.path.join(self.base, '.budowa.lock')
        open(p, 'a').close()
        fd = os.open(p, os.O_RDONLY)
        fcntl.flock(fd, fcntl.LOCK_SH)
        t = threading.Timer(0.12, lambda: (fcntl.flock(fd, fcntl.LOCK_UN), os.close(fd)))
        t.start()
        try:
            b = silnik.Blokada(p).zajmij({'pid': 1})
            b.zwolnij()
        finally:
            t.join()
        # prawdziwie zajęta blokada nadal odmawia
        b = silnik.Blokada(p).zajmij({'pid': 1, 'id': C})
        try:
            with self.assertRaises(silnik.Zajete):
                silnik.Blokada(p).zajmij()
        finally:
            b.zwolnij()


if __name__ == '__main__':
    unittest.main()
