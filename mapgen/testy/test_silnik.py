"""Testy silnika mapgen 2 na etapach-atrapach (bez sieci, bez prawdziwych danych). Każda budowa w osobnym procesie,
w katalogu tymczasowym (MAPGEN_BASE). Uruchomienie z katalogu repozytorium: python3 -m unittest discover -s mapgen/testy -v"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

sys.dont_write_bytecode = True
TU = os.path.dirname(os.path.abspath(__file__))
MAPGEN = os.path.dirname(TU)
sys.path[:0] = [MAPGEN, TU]

import pakiet  # noqa: E402
import silnik  # noqa: E402
import pomoc  # noqa: E402
from etapy import KLUCZE  # noqa: E402

HASLO = 'haslo-testowe-silnika'
ZGODA = 'ADRIAN-20261217-SILNIK-01'
POLA_STANU = ('status', 'generator', 'wersja_kontraktu', 'region', 'aktualizacja', 'budowa', 'postep', 'zrodla', 'bramki', 'paczka',
              'bramka_publikacji', 'blad', 'blad_szczegoly', 'dziennik_ogon', 'decyzja')

# Atrapa etapu: zachowanie sterowane plikiem BASE/ster.json {klucz: {...}}; każde wykonanie dopisuje klucz do BASE/licznik.log.
ATRAPA = r'''
import json, os, time
from silnik import BladEtapu
KLUCZ = %(klucz)r
NAZWA = 'Atrapa ' + KLUCZ
OCZEKIWANE_S = 2

def _ster(ctx):
    try:
        with open(os.path.join(ctx.base, 'ster.json')) as f:
            return json.load(f).get(KLUCZ, {})
    except Exception:
        return {}

def wejscia(ctx):
    return {'wejscie': _ster(ctx).get('wejscie', 1)}

def wykonaj(ctx):
    s = _ster(ctx)
    with open(os.path.join(ctx.base, 'licznik.log'), 'a') as f:
        f.write(KLUCZ + '\n')
    ctx.log('atrapa %%s pracuje' %% KLUCZ)
    if s.get('blad'):
        raise BladEtapu('celowy błąd atrapy ' + KLUCZ)
    if s.get('sh'):
        ctx.sh(['sleep', str(s['sh'])])
    if s.get('sh_blad'):
        ctx.sh(['sh', '-c', 'echo wyjscie-procesu; exit 7'])
    for _ in range(int(s.get('py_spij', 0) * 10)):
        time.sleep(0.1)
    if s.get('lab'):
        import pomoc
        pomoc.zapisz_drzewo(ctx.praca, pomoc.pliki_lab())
        pomoc.zapisz_drzewo(ctx.praca, {'build-inputs.json': pomoc.jb({'osm_release': 'geofabrik-2026-12-07T21:21:35+00:00',
                                                                      'overture_release': '2026-11-18.0', 'poland': {'sha256': 'ab' * 32, 'bytes': 1}}),
                                        'poi-snapshot.json': pomoc.pliki_lab()['evidence/poi-snapshot.json']})
    os.makedirs(ctx.praca, exist_ok=True)
    open(os.path.join(ctx.praca, KLUCZ + '.txt'), 'w').write('ok')
    return {'szczegol': 'atrapa ' + KLUCZ + ' gotowa', 'liczba': 1}
'''

URUCHOM = ("import sys; sys.dont_write_bytecode=True; sys.path[:0]=[%r, %r, %r]; import mapgen; "
           "sys.exit(mapgen.main(sys.argv[1:], etapy_pakiet=%r))")


def czytaj(p):
    with open(p, encoding='utf-8') as f:
        return f.read()


class Baza(unittest.TestCase):
    prawdziwe = ()   # klucze etapów, dla których atrapa = kopia prawdziwego modułu

    def setUp(self):
        self.t = tempfile.mkdtemp(prefix='mapgen-silnik-')
        self.base = os.path.join(self.t, 'base')
        os.makedirs(os.path.join(self.base, 'mapgen'))
        self.pak = 'atrapy_%d' % (abs(hash(self.t)) % 10 ** 8)
        self.korzen = os.path.join(self.t, 'mod')
        d = os.path.join(self.korzen, self.pak)
        os.makedirs(d)
        open(os.path.join(d, '__init__.py'), 'w').close()
        for k in KLUCZE:
            with open(os.path.join(d, k + '.py'), 'w') as f:
                if k in self.prawdziwe:
                    f.write(czytaj(os.path.join(MAPGEN, 'etapy', k + '.py')))
                else:
                    f.write(ATRAPA % {'klucz': k})
        self.params({'approval_id': ZGODA, 'integration_only': True})
        self.ster({})

    def tearDown(self):
        shutil.rmtree(self.t, ignore_errors=True)

    def params(self, p):
        with open(os.path.join(self.base, 'mapgen', 'params.json'), 'w') as f:
            json.dump(p, f)

    def ster(self, s):
        with open(os.path.join(self.base, 'ster.json'), 'w') as f:
            json.dump(s, f)

    def env(self):
        e = dict(os.environ, MAPGEN_BASE=self.base, PYTHONDONTWRITEBYTECODE='1')
        return e

    def cmd(self, *args):
        return [sys.executable, '-c', URUCHOM % (MAPGEN, self.korzen, TU, self.pak)] + list(args)

    def run_(self, *args, stdin=None, timeout=120):
        r = subprocess.run(self.cmd(*args), env=self.env(), capture_output=True, timeout=timeout, input=stdin)
        return r.returncode, r.stdout.decode('utf-8', 'replace') + r.stderr.decode('utf-8', 'replace')

    def popen(self, *args):
        p = subprocess.Popen(self.cmd(*args), env=self.env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.addCleanup(p.stdout.close)
        return p

    def stan(self):
        with open(os.path.join(self.base, 'stan.json'), encoding='utf-8') as f:
            return json.load(f)

    def licznik(self):
        try:
            with open(os.path.join(self.base, 'licznik.log')) as f:
                return f.read().split()
        except OSError:
            return []

    def budowy(self):
        return sorted(os.listdir(os.path.join(self.base, 'budowy')))

    def czekaj(self, warunek, limit=30):
        t0 = time.time()
        while time.time() - t0 < limit:
            if warunek():
                return True
            time.sleep(0.1)
        return False

    def sprawdz_stan(self, d):
        for k in POLA_STANU:
            self.assertIn(k, d)
        self.assertEqual(d['generator'], 'mapgen')
        self.assertEqual(d['wersja_kontraktu'], 2)
        self.assertEqual(len(d['postep']['kroki']), 12)
        self.assertEqual([k['krok'] for k in d['postep']['kroki']], KLUCZE)
        for k in d['postep']['kroki']:
            self.assertIn(k['stan'], ('oczekuje', 'trwa', 'zrobiony', 'pominiety', 'blad'))
            for p in ('nazwa', 's', 'oczekiwane_s', 'szczegol'):
                self.assertIn(p, k)
        for p in ('sha256', 'format_grafu', 'graph_generation_id', 'files_sha256', 'release_approval_id', 'integration_only', 'podpisana', 'bytes'):
            self.assertIn(p, d['paczka'])
        self.assertIn(d['status'], ('bezczynny', 'buduje', 'zatrzymywanie', 'zatrzymana', 'blad', 'czeka_na_podpis', 'gotowa_do_publikacji'))
        self.assertTrue(0 <= d['postep']['procent'] <= 100)


class TestSilnik(Baza):
    def test_pelny_przebieg(self):
        kod, out = self.run_('build', '--new')
        self.assertEqual(kod, 0, out)
        self.assertEqual(self.licznik(), KLUCZE)
        d = self.stan()
        self.sprawdz_stan(d)
        self.assertEqual([k['stan'] for k in d['postep']['kroki']], ['zrobiony'] * 12)
        self.assertEqual(d['postep']['kroki'][1]['nazwa'], 'Atrapa osm')
        kat = d['budowa']['katalog']
        self.assertEqual(pakiet.wczytaj_json(os.path.join(kat, 'budowa.json'))['stan'], 'zwalidowana')
        e = pakiet.wczytaj_json(os.path.join(kat, 'etapy', 'osm.json'))
        self.assertEqual(e['stan'], 'zrobiony')
        self.assertEqual(len(e['wejscia_sha256']), 64)
        self.assertEqual(e['wynik']['liczba'], 1)
        self.assertTrue(os.path.isfile(os.path.join(kat, 'dziennik.log')))
        self.assertTrue(any('atrapa osm pracuje' in w for w in czytaj(os.path.join(kat, 'dziennik.log')).splitlines()))
        self.assertFalse(os.path.exists(os.path.join(self.base, 'biezaca.json')))  # atrapa walidacji nie zapisuje biezaca.json
        # status bez trwającej budowy: poprawny JSON
        kod, out = self.run_('status')
        self.assertEqual(kod, 0)
        self.sprawdz_stan(json.loads(out))
        kod, out = self.run_('list')
        self.assertEqual(kod, 0)
        lst = json.loads(out)
        self.assertEqual(len(lst), 1)
        self.assertEqual(lst[0]['stan'], 'zwalidowana')
        # zakończonej budowy nie wznawia się
        kod, out = self.run_('build', '--resume')
        self.assertEqual(kod, 2)
        self.assertIn('nic do wznowienia', out)

    def test_blad_etapu_i_wznowienie(self):
        self.ster({'graf_ir': {'blad': True}})
        kod, out = self.run_('build', '--new')
        self.assertEqual(kod, 2, out)
        d = self.stan()
        self.sprawdz_stan(d)
        self.assertEqual(d['status'], 'blad')
        self.assertTrue(d['blad'].startswith('[graf_ir]'))
        self.assertEqual(d['blad_szczegoly']['etap'], 'graf_ir')
        self.assertIn('celowy błąd', d['blad_szczegoly']['komunikat'])
        self.assertTrue(any('atrapa graf_ir pracuje' in w for w in d['blad_szczegoly']['ogon']))
        self.assertTrue(len(d['blad_szczegoly']['ogon']) <= 30)
        self.assertTrue(d['dziennik_ogon'])
        self.assertEqual([k['stan'] for k in d['postep']['kroki']][:5], ['zrobiony'] * 4 + ['blad'])
        self.assertEqual(self.licznik(), KLUCZE[:5])
        # wznowienie: etapy zrobione pominięte, błędny ponowiony
        self.ster({})
        kod, out = self.run_('build', '--resume')
        self.assertEqual(kod, 0, out)
        self.assertEqual(self.licznik(), KLUCZE[:5] + KLUCZE[4:])
        d = self.stan()
        self.assertEqual([k['stan'] for k in d['postep']['kroki']], ['pominiety'] * 4 + ['zrobiony'] * 8)
        self.assertIsNone(d['blad'])
        self.assertEqual(len(self.budowy()), 1)

    def test_blad_silnika_przed_pierwszym_etapem_trafia_do_stanu(self):
        """Regresja: wyjątek w przygotowaniu budowy (przed etapami) kończył mapgen samym śladem na stdout, a stan.json dalej
        pokazywał poprzedni stan. Teraz: kod 2, status „blad”, etap „silnik”, komunikat i ślad w blad_szczegoly."""
        self.ster({'osm': {'blad': True}})
        self.assertEqual(self.run_('build', '--new')[0], 2)
        kat = os.path.join(self.base, 'budowy', self.budowy()[-1])
        os.remove(os.path.join(kat, 'dziennik.log'))
        os.mkdir(os.path.join(kat, 'dziennik.log'))       # dziennika nie da się otworzyć
        self.ster({})
        kod, out = self.run_('build', '--resume')
        self.assertEqual(kod, 2, out)
        self.assertIn('STOP [silnik]', out)
        d = self.stan()
        self.sprawdz_stan(d)
        self.assertEqual(d['status'], 'blad')
        self.assertTrue(d['blad'].startswith('[silnik] błąd silnika mapgen'), d['blad'])
        self.assertEqual(d['blad_szczegoly']['etap'], 'silnik')
        self.assertTrue(any('Traceback' in w or 'Error' in w for w in d['blad_szczegoly']['ogon']))
        self.assertIsNone(silnik.kto_buduje(self.base))      # blokada zwolniona

    def test_dlugie_wiersze_dziennika_sa_przycinane_w_stanie(self):
        """stan.json trafia do status.json agenta, który Stacja czyta do 256 KB: jeden bardzo długi wiersz nie może go rozsadzić."""
        self.assertEqual(silnik.przytnij('abc'), 'abc')
        self.assertTrue(len(silnik.przytnij('x' * 100000)) < silnik.MAKS_WIERSZ + 60)
        p = os.path.join(self.t, 'log')
        with open(p, 'w', encoding='utf-8') as f:
            f.write('krótki\n' + 'ż' * 50000 + '\nostatni\n')
        o = silnik.ogon_pliku(p, 50)
        self.assertEqual(o[-1], 'ostatni')
        self.assertTrue(all(len(w) < silnik.MAKS_WIERSZ + 60 for w in o))
        self.assertIn('całość w dzienniku', o[-2])

    def test_path_dla_launchd(self):
        from unittest import mock
        d = os.path.join(self.t, 'brew')
        os.makedirs(d)
        with mock.patch.object(silnik, 'KATALOGI_NARZEDZI', (d, os.path.join(self.t, 'nie-ma'))), \
                mock.patch.dict(os.environ, {'PATH': '/usr/bin:/bin'}):
            silnik.uzupelnij_path()
            self.assertEqual(os.environ['PATH'], '/usr/bin:/bin' + os.pathsep + d)
            silnik.uzupelnij_path()
            self.assertEqual(os.environ['PATH'].count(d), 1)

    def test_blad_polecenia_ogon_z_wyjscia_procesu(self):
        self.ster({'osm': {'sh_blad': True}})
        kod, out = self.run_('build', '--new')
        self.assertEqual(kod, 2, out)
        d = self.stan()
        self.assertIn('kodem 7', d['blad'])
        self.assertTrue(any('wyjscie-procesu' in w for w in d['blad_szczegoly']['ogon']))

    def test_zmiana_wejsc_i_kodu_ponawia_etap(self):
        self.ster({'kafle': {'blad': True}})
        self.assertEqual(self.run_('build', '--new')[0], 2)
        # zmiana tożsamości wejść etapu osm i kodu etapu overture; walidacja pada, żeby budowa została niezakończona
        self.ster({'osm': {'wejscie': 2}, 'walidacja': {'blad': True}})
        p = os.path.join(self.korzen, self.pak, 'overture.py')
        with open(p, 'a') as f:
            f.write('\n# zmiana kodu\n')
        kod, out = self.run_('build', '--resume')
        self.assertEqual(kod, 2, out)
        drugi = self.licznik()[KLUCZE.index('kafle') + 1:]
        self.assertEqual(drugi, ['osm', 'overture'] + KLUCZE[KLUCZE.index('kafle'):])
        st = {k['krok']: k['stan'] for k in self.stan()['postep']['kroki']}
        self.assertEqual(st['kontrola_wstepna'], 'pominiety')
        self.assertEqual(st['osm'], 'zrobiony')
        self.assertEqual(st['poi_snapshot'], 'pominiety')
        self.assertEqual(st['walidacja'], 'blad')
        # wspólny moduł pakietu etapów (_wspolne.py): jego zmiana ponawia wszystkie etapy
        with open(os.path.join(self.korzen, self.pak, '_wspolne.py'), 'w') as f:
            f.write('X = 1\n')
        self.ster({'osm': {'wejscie': 2}})
        kod, out = self.run_('build', '--resume')
        self.assertEqual(kod, 0, out)
        self.assertEqual(self.licznik()[-12:], KLUCZE)

    def test_brak_modulu_etapu_to_blad_tego_etapu(self):
        os.remove(os.path.join(self.korzen, self.pak, 'rdzen.py'))
        kod, out = self.run_('build', '--new')
        self.assertEqual(kod, 2, out)
        d = self.stan()
        self.assertEqual(d['blad_szczegoly']['etap'], 'rdzen')
        self.assertIn('nie można wczytać modułu', d['blad'])
        self.assertEqual(self.licznik(), KLUCZE[:KLUCZE.index('rdzen')])

    def _czekaj_na_etap(self, klucz, p):
        def ok():
            try:
                d = self.stan()
            except Exception:
                return False
            return any(k['krok'] == klucz and k['stan'] == 'trwa' for k in d['postep']['kroki'])
        self.assertTrue(self.czekaj(ok), 'etap %s nie wystartował: %s' % (klucz, p.stdout.read1(10000) if p.poll() is not None else ''))

    def test_stop_procesu_etapu(self):
        self.ster({'rdzen': {'sh': 60}})
        p = self.popen('build', '--new')
        self._czekaj_na_etap('rdzen', p)
        kat = self.stan()['budowa']['katalog']
        self.assertTrue(self.czekaj(lambda: os.path.exists(os.path.join(kat, '.etap.pgid'))))
        pg = int(czytaj(os.path.join(kat, '.etap.pgid')))
        t0 = time.time()
        kod, out = self.run_('stop')
        self.assertEqual(kod, 0, out)
        self.assertEqual(p.wait(timeout=60), 3)
        self.assertLess(time.time() - t0, 30)
        with self.assertRaises(ProcessLookupError):
            os.killpg(pg, 0)
        d = self.stan()
        self.sprawdz_stan(d)
        self.assertEqual(d['status'], 'zatrzymana')
        self.assertEqual(pakiet.wczytaj_json(os.path.join(kat, 'etapy', 'rdzen.json'))['stan'], 'zatrzymany')
        # wznowienie kończy budowę; zatrzymany etap jest powtórzony
        self.ster({})
        kod, out = self.run_('build', '--resume')
        self.assertEqual(kod, 0, out)
        self.assertEqual(self.licznik().count('rdzen'), 2)
        self.assertEqual(self.licznik().count('osm'), 1)
        self.assertFalse(os.path.exists(os.path.join(kat, 'STOP')))

    def test_stop_etapu_w_pythonie(self):
        self.ster({'ciekawe': {'py_spij': 60}})
        p = self.popen('build', '--new')
        self._czekaj_na_etap('ciekawe', p)
        kod, out = self.run_('stop')
        self.assertEqual(kod, 0, out)
        self.assertEqual(p.wait(timeout=30), 3)
        self.assertEqual(self.stan()['status'], 'zatrzymana')

    def test_druga_budowa_zajete_i_stan_zawsze_poprawny(self):
        self.ster({'overture': {'py_spij': 3}, 'osm': {'sh': 2}})
        p = self.popen('build', '--new')
        self._czekaj_na_etap('osm', p)
        kod, out = self.run_('build', '--new')
        self.assertEqual(kod, 4, out)
        self.assertIn('budowa już trwa', out)
        kod, out = self.run_('build', '--resume')
        self.assertEqual(kod, 4, out)
        # stan.json czytany w trakcie budowy: zawsze poprawny JSON z polami kontraktu
        n = 0
        widziane = set()
        while p.poll() is None:
            d = self.stan()
            self.sprawdz_stan(d)
            widziane.add(d['status'])
            n += 1
            time.sleep(0.05)
        self.assertEqual(p.returncode, 0)
        self.assertGreater(n, 10)
        self.assertIn('buduje', widziane)
        self.assertEqual(len(self.budowy()), 1)
        self.assertEqual(self.run_('stop')[1].strip(), 'żadna budowa nie trwa')

    def test_zachowaj_budowy(self):
        self.params({'approval_id': ZGODA, 'zachowaj_budowy': 2})
        for _ in range(3):
            self.assertEqual(self.run_('build', '--new')[0], 0)
        self.assertEqual(len(self.budowy()), 2)

    def test_przerwana_bez_zapisu_widoczna_jako_zatrzymana(self):
        self.ster({'osm': {'py_spij': 60}})
        p = self.popen('build', '--new')
        self._czekaj_na_etap('osm', p)
        p.send_signal(signal.SIGKILL)
        p.wait()
        kod, out = self.run_('status')
        d = json.loads(out)
        self.assertEqual(d['status'], 'zatrzymana')
        self.assertIn('nieoczekiwanie', d['decyzja'])
        self.ster({})
        self.assertEqual(self.run_('build', '--resume')[0], 0)


class TestCalosc(Baza):
    """Etapy 1–10: atrapy (10 tworzy układ praca/ jak dawny ws); 11 i 12: prawdziwe moduły z operatorem-atrapą; potem sign i publish-check."""
    prawdziwe = ('skladanie', 'walidacja')

    def setUp(self):
        super().setUp()
        # operator-atrapa w miejscu kodu: silnik bierze ctx.operator = <kod>/operator, więc kod mapgen kopiujemy do katalogu testu
        kod = os.path.join(self.t, 'kod', 'abc1234', 'mapgen')
        os.makedirs(kod)
        for fn in ('mapgen.py', 'silnik.py', 'pakiet.py', 'tablet.py', 'porzadki.py'):
            shutil.copy(os.path.join(MAPGEN, fn), kod)
        shutil.copytree(os.path.join(MAPGEN, 'etapy'), os.path.join(kod, 'etapy'))
        pomoc.operator_atrapa(os.path.join(kod, 'operator'))
        self.kod = kod
        self.klucz = pomoc.klucz_testowy(os.path.join(self.t, 'klucz'), HASLO)
        self.params({'approval_id': ZGODA, 'integration_only': True, 'key': self.klucz})
        self.ster({'ciekawe': {'lab': True}})

    def cmd(self, *args):
        return [sys.executable, '-c', URUCHOM % (self.kod, self.korzen, TU, self.pak)] + list(args)

    def test_calosc_build_sign_publish_check(self):
        kod, out = self.run_('build', '--new')
        self.assertEqual(kod, 0, out)
        d = self.stan()
        self.sprawdz_stan(d)
        self.assertEqual(d['status'], 'czeka_na_podpis')
        self.assertEqual(d['budowa']['kod_commit'], 'abc1234')
        bz = pakiet.wczytaj_json(os.path.join(self.base, 'biezaca.json'))
        for k in ('id', 'paczka', 'sha256', 'files_sha256', 'graph_generation_id', 'zrodla', 'czas'):
            self.assertIn(k, bz)
        self.assertEqual(bz['zrodla'], {'osm': '2026-12-07', 'overture': '2026-11-18.0'})
        self.assertEqual(d['paczka']['files_sha256'], bz['files_sha256'])
        self.assertFalse(d['paczka']['podpisana'])
        zr = {z['nazwa']: z for z in d['zrodla']}
        self.assertEqual(zr['OSM (PBF)']['wersja'], '2026-12-07')
        self.assertEqual(zr['Overture Places']['wersja'], '2026-11-18.0')
        self.assertEqual({g['id']: g['stan'] for g in d['bramki']}['dataset'], 'ok')
        self.assertFalse(os.path.exists(os.path.join(self.kod, '__pycache__')))
        self.assertFalse(os.path.exists(os.path.join(self.kod, 'etapy', '__pycache__')))
        # przed podpisem bramka nie pozwala
        self.assertEqual(self.run_('publish-check')[0], 3)
        # złe hasło: kod 5, paczka bez zmian
        przed = pakiet.sha_pliku(bz['paczka'])
        kod, out = self.run_('sign', '--passin-stdin', stdin=b'zle\n')
        self.assertEqual(kod, 5, out)
        self.assertNotIn('zle', out.replace('złe', ''))
        self.assertEqual(przed, pakiet.sha_pliku(bz['paczka']))
        # dobre hasło
        kod, out = self.run_('sign', '--passin-stdin', stdin=(HASLO + '\n').encode())
        self.assertEqual(kod, 0, out)
        self.assertNotIn(HASLO, out)
        d = self.stan()
        self.assertTrue(d['paczka']['podpisana'])
        self.assertEqual(d['status'], 'gotowa_do_publikacji')
        kod, out = self.run_('publish-check')
        self.assertEqual(kod, 0, out)
        kod, out = self.run_('publish-check', '--tryb', 'publikacja')
        self.assertEqual(kod, 3, out)
        # drugi sign: nic nie robi
        self.assertEqual(self.run_('sign', '--passin-stdin', stdin=(HASLO + '\n').encode())[0], 0)
        # dziennik nie zawiera hasła
        kat = d['budowa']['katalog']
        self.assertNotIn(HASLO, czytaj(os.path.join(kat, 'dziennik.log')))
        # nowa budowa kończy się błędem: bieżąca (podpisana) paczka zostaje podpisana i bieżąca
        self.ster({'ciekawe': {'lab': True}, 'osm': {'blad': True}})
        self.assertEqual(self.run_('build', '--new')[0], 2)
        d2 = self.stan()
        self.assertEqual(d2['status'], 'blad')
        self.assertTrue(d2['paczka']['podpisana'])
        self.assertEqual(pakiet.wczytaj_json(os.path.join(self.base, 'biezaca.json'))['id'], bz['id'])
        kod, out = self.run_('attest', 'konsument', 'ok', '--note', 'odczyt T797 PASS')
        self.assertEqual(kod, 0)
        self.assertEqual({g['id']: g for g in self.stan()['bramki']}['konsument']['stan'], 'ok')

    def test_wznowienie_po_bledzie_skladania_nie_wymaga_budowy_od_zera(self):
        """Regresja: po assemble.py (działa raz na katalog praca) błąd układu końcowego, np. zły approval_id, musi dać się naprawić
        przez poprawkę params.json i „Wznów”. Kontrola wstępna (etap 1) wykonuje się przy wznowieniu od nowa i nie może unieważniać
        gotowego pakietu LAB (dawniej: „powstał z innych wyników etapów 1–10 … zbuduj od nowa”, czyli 4–5 godzin od początku)."""
        self.params({'approval_id': 'zła zgoda!', 'integration_only': True, 'key': self.klucz})
        kod, out = self.run_('build', '--new')
        self.assertEqual(kod, 2, out)
        d = self.stan()
        self.assertEqual(d['blad_szczegoly']['etap'], 'skladanie')
        self.assertIn('approval_id', d['blad'])
        self.assertFalse(os.path.exists(os.path.join(self.base, 'biezaca.json')))
        self.params({'approval_id': ZGODA, 'integration_only': True, 'key': self.klucz})
        self.ster({'ciekawe': {'lab': True}, 'kontrola_wstepna': {'wejscie': 2}})     # etap 1 ma inne wejścia i wykona się od nowa
        n = len(self.licznik())
        kod, out = self.run_('build', '--resume')
        self.assertEqual(kod, 0, out)
        self.assertEqual(self.licznik()[n:], ['kontrola_wstepna'])      # etapy 2–10 pominięte, assemble.py nie był wołany drugi raz
        self.assertEqual(self.stan()['status'], 'czeka_na_podpis')
        # natomiast ponowne wykonanie etapu piszącego do praca/ po assemble.py nadal jest odmową (z jasnym komunikatem)
        self.ster({'ciekawe': {'lab': True}, 'kontrola_wstepna': {'wejscie': 2}, 'rdzen': {'wejscie': 2}})
        self.params({'approval_id': ZGODA + 'b', 'integration_only': True, 'key': self.klucz})
        b1 = self.budowy()[-1]
        bj = os.path.join(self.base, 'budowy', b1, 'budowa.json')
        with open(bj) as f:
            j = json.load(f)
        j['stan'] = 'blad'
        with open(bj, 'w') as f:
            json.dump(j, f)
        kod, out = self.run_('build', '--resume', b1)
        self.assertEqual(kod, 2, out)
        self.assertIn('zbuduj od nowa', self.stan()['blad'])

    def test_walidacja_nieudana_nie_rusza_biezacej(self):
        self.params({'approval_id': ZGODA, 'integration_only': True, 'key': self.klucz})
        # pierwsza budowa: OK -> biezaca
        self.assertEqual(self.run_('build', '--new')[0], 0)
        bz = pakiet.wczytaj_json(os.path.join(self.base, 'biezaca.json'))
        # druga: assemble pada -> błąd składania, biezaca bez zmian
        e = dict(self.env(), ATRAPA_ASSEMBLE_BLAD='1')
        r = subprocess.run(self.cmd('build', '--new'), env=e, capture_output=True, timeout=120)
        self.assertEqual(r.returncode, 2)
        d = self.stan()
        self.assertEqual(d['blad_szczegoly']['etap'], 'skladanie')
        self.assertTrue(any('celowy blad' in w for w in d['blad_szczegoly']['ogon']))
        self.assertEqual(pakiet.wczytaj_json(os.path.join(self.base, 'biezaca.json')), bz)


class TestKontrolaWstepna(unittest.TestCase):
    """Prawdziwy etap 1 z narzędziami-atrapami w PATH i operatorem-atrapą."""

    def setUp(self):
        import types
        self.t = tempfile.mkdtemp(prefix='mapgen-kw-')
        self.bin = os.path.join(self.t, 'bin')
        os.makedirs(self.bin)
        for n in ('osmium', 'tippecanoe'):
            p = os.path.join(self.bin, n)
            with open(p, 'w') as f:
                f.write('#!/bin/sh\necho "%s 1.0"\n' % n)
            os.chmod(p, 0o755)
        self.stary_path = os.environ['PATH']
        os.environ['PATH'] = self.bin + os.pathsep + self.stary_path
        # SDK overturemaps to pakiet Pythona (nie polecenie w PATH): atrapa pakietu + interpreter, który go widzi
        site = os.path.join(self.t, 'sdk')
        pomoc.zapisz_drzewo(site, {'overturemaps/__init__.py': b'def record_batch_reader(*a, **k): pass\n',
                                   'overturemaps/core.py': b'def get_latest_release(): return "2026-12-10.0"\n',
                                   'overturemaps/writers.py': b'def copy(*a): pass\ndef get_writer(*a, **k): pass\n'})
        self.ovpython = os.path.join(self.t, 'ovpython')
        with open(self.ovpython, 'w') as f:
            f.write('#!/bin/sh\nPYTHONPATH="%s" exec "%s" -B "$@"\n' % (site, sys.executable))
        os.chmod(self.ovpython, 0o755)
        op = pomoc.operator_atrapa(os.path.join(self.t, 'operator'))
        for f_ in ('graph/PINS.json', 'legacy/beta_acceptance.py', 'prg/PRG-PROVENANCE.json', 'prg/admin-index.json'):
            pomoc.zapisz_drzewo(op, {f_: b'{}'})
        with open(os.path.join(op, 'SHA256SUMS'), 'w') as f:
            f.write('%s  assemble.py\n' % pakiet.sha_pliku(os.path.join(op, 'assemble.py')))
        stare = os.path.join(self.t, 'stare')
        pomoc.zapisz_drzewo(stare, {'prg/prg-lines.geojsonseq.gz': b'prg', 'ws/glyphs/Noto/0-255.pbf': b'g', 'ws/wiki-cache.json': b'{}'})
        self.log = []
        self.ctx = types.SimpleNamespace(
            base=os.path.join(self.t, 'base'), zasoby=os.path.join(self.t, 'base', 'zasoby'), operator=op,
            params={'approval_id': ZGODA, 'integration_only': True, 'key': '', 'min_wolne_gb': 0, 'overture_python': self.ovpython,
                    'zasoby_zrodla': {'prg': os.path.join(stare, 'prg'), 'glyphs': os.path.join(stare, 'ws', 'glyphs'),
                                      'dem': os.path.join(stare, 'ws', 'dem'), 'wiki/wiki-cache.json': os.path.join(stare, 'ws', 'wiki-cache.json'),
                                      'wiki/wikidata-cache.json': os.path.join(stare, 'ws', 'wikidata-cache.json')}},
            log=self.log.append, szczegol=self.log.append)
        import importlib
        self.kw = importlib.import_module('etapy.kontrola_wstepna')

    def tearDown(self):
        os.environ['PATH'] = self.stary_path
        shutil.rmtree(self.t, ignore_errors=True)

    def test_zasila_zasoby_i_liczy_sumy(self):
        w = self.kw.wykonaj(self.ctx)
        self.assertEqual(sorted(w['zasoby']), ['glyphs', 'prg', 'wiki/wiki-cache.json'])
        self.assertTrue(os.path.isfile(os.path.join(self.ctx.zasoby, 'prg', 'prg-lines.geojsonseq.gz')))
        self.assertTrue(os.path.isfile(os.path.join(self.ctx.zasoby, 'prg.sha256')))
        self.assertEqual(w['narzedzia']['osmium'], 'osmium 1.0')
        self.assertTrue(any('brak klucza' in x for x in w['uwagi']))
        self.assertIsInstance(self.kw.wejscia(self.ctx), dict)
        # drugi raz: zasoby już są, nic nie kopiuje
        self.assertEqual(self.kw.wykonaj(self.ctx)['zasoby'], w['zasoby'])

    def test_braki_to_blad(self):
        from silnik import BladEtapu
        self.ctx.params['approval_id'] = None
        self.ctx.params['zasoby_zrodla']['prg'] = os.path.join(self.t, 'nie-ma')
        with open(os.path.join(self.ctx.operator, 'assemble.py'), 'a') as f:
            f.write('# zmiana\n')
        with self.assertRaises(BladEtapu) as e:
            self.kw.wykonaj(self.ctx)
        t = str(e.exception)
        self.assertIn('approval_id', t)
        self.assertIn('brak zasobu prg', t)
        self.assertIn('SHA256SUMS', t)
        self.assertIn('3 problemy', t)
        self.assertIn('(1) ', t)
        self.assertIn('(3) ', t)

    def test_overturemaps_to_pakiet_pythona_nie_narzedzie(self):
        """Regresja: „brak narzędzia overturemaps w PATH (brew install overturemaps / pip3 install overturemaps)”."""
        from silnik import BladEtapu
        w = self.kw.wykonaj(self.ctx)       # w PATH nie ma polecenia overturemaps, a kontrola przechodzi (SDK jest w interpreterze)
        self.assertEqual(w['narzedzia']['overturemaps (python)'], self.ovpython)
        self.assertNotIn('overturemaps', w['narzedzia'])
        self.ctx.params['overture_python'] = sys.executable      # interpreter bez SDK
        os.remove(os.path.join(self.bin, 'tippecanoe'))
        stary = os.environ['PATH']
        # katalogi systemowe bez tippecanoe: komputer testowy może mieć je zainstalowane w /usr/bin
        system = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, system, True)
        for kat in ('/usr/bin', '/bin'):
            for n in os.listdir(kat):
                if not n.startswith('tippecanoe') and not os.path.lexists(os.path.join(system, n)):
                    os.symlink(os.path.join(kat, n), os.path.join(system, n))
        os.environ['PATH'] = self.bin + os.pathsep + system
        try:
            with self.assertRaises(BladEtapu) as e:
                self.kw.wykonaj(self.ctx)
        finally:
            os.environ['PATH'] = stary
        t = str(e.exception)
        self.assertNotIn('brew install overturemaps', t)
        self.assertNotIn('narzędzia overturemaps', t)
        self.assertIn('brak narzędzia tippecanoe (Homebrew: brew install tippecanoe)', t)
        self.assertEqual(t.count('pip install overturemaps'), 1)      # wskazówka o SDK raz, przy SDK
        self.assertIn('Pythona 3.11', t)

    def test_extra_dir_ostrzezenie(self):
        ed = os.path.join(self.t, 'dodatkowe')
        pomoc.zapisz_drzewo(ed, {'shortcuts-0123456789abcdef.apxcch': b'x'})
        self.ctx.params['extra_dir'] = ed
        w = self.kw.wykonaj(self.ctx)
        self.assertTrue(any('extra_dir' in u and 'usuń extra_dir' in u for u in w['uwagi']))


if __name__ == '__main__':
    unittest.main()
