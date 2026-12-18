"""Testy wysyłki na tablet (mapgen/tablet.py, KONTRAKT.md p. 9.1) z atrapą `adb` w PATH (testy/atrapa_adb.py) i prawdziwą,
podpisaną paczką testową. Bez prawdziwego adb i tabletu. Uruchomienie: python3 -m unittest discover -s mapgen/testy -v"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.dont_write_bytecode = True
TU = os.path.dirname(os.path.abspath(__file__))
MAPGEN = os.path.dirname(TU)
sys.path[:0] = [MAPGEN, TU]

import pakiet  # noqa: E402
import pomoc  # noqa: E402
import silnik  # noqa: E402
import tablet  # noqa: E402

HASLO = 'haslo-testowe-tabletu'
ZGODA = 'ADRIAN-20261218-TABLET-01'
ID = '20261218-093153'
SERIAL = 'R52N50ABCDEF'
CEL = '/sdcard/Download/APEX-MAP-POLAND-GRAPH2-RC-%s.zip' % ID
TABLET = [{'serial': SERIAL, 'stan': 'device', 'model': 'SM_T797'}]


def zrob_paczke(base, klucz, roboczy):
    """BASE z jedną zwalidowaną (VALIDATION.json), podpisaną paczką bieżącą, jak po `build` + `sign`."""
    pd = os.path.join(base, 'budowy', ID, 'paczka')
    os.makedirs(pd)
    op = pomoc.operator_atrapa(os.path.join(roboczy, 'operator'))
    rap = pakiet.zloz(pomoc.zrob_lab_zip(os.path.join(roboczy, 'lab.zip')), pd, ZGODA, True)
    R = pakiet.waliduj(pd, op, approval_id=ZGODA, integration_only=True)
    assert R['technical_validation'] == 'PASS', R
    pakiet.podpisz(pd, klucz, rap['files_sha256'], ZGODA, True, haslo=HASLO)
    silnik.jw(os.path.join(base, 'budowy', ID, 'budowa.json'), {'id': ID, 'stan': 'zwalidowana', 'start': '2026-12-18T08:31:53Z',
                                                              'koniec': '2026-12-18T13:00:00Z', 'przebieg': {}})
    silnik.jw(os.path.join(base, 'biezaca.json'), {'id': ID, 'paczka': os.path.join(pd, pakiet.NAZWA_PACZKI), 'sha256': rap['archive_sha256'],
                                                   'files_sha256': rap['files_sha256'], 'graph_generation_id': rap['graph_generation_id'],
                                                   'zrodla': {'osm': '2026-12-17', 'overture': '2026-12-16.0'}, 'czas': '2026-12-18T13:00:00Z',
                                                   'integration_only': True})
    os.makedirs(os.path.join(base, 'mapgen'), exist_ok=True)
    silnik.jw(os.path.join(base, 'mapgen', 'params.json'), {'approval_id': ZGODA, 'integration_only': True, 'key': klucz})
    silnik.pub_check(base, 'integracja')
    return os.path.join(pd, pakiet.NAZWA_PACZKI)


class Baza(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.wzor = tempfile.mkdtemp(prefix='mapgen-tablet-wzor-')
        cls.klucz = pomoc.klucz_testowy(os.path.join(cls.wzor, 'klucz'), HASLO)
        cls.base0 = os.path.join(cls.wzor, 'base')
        zrob_paczke(cls.base0, cls.klucz, os.path.join(cls.wzor, 'rob'))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.wzor, ignore_errors=True)

    def setUp(self):
        self.t = tempfile.mkdtemp(prefix='mapgen-tablet-')
        self.addCleanup(shutil.rmtree, self.t, True)
        self.base = os.path.join(self.t, 'base')
        shutil.copytree(self.base0, self.base, symlinks=True)
        self.paczka = os.path.join(self.base, 'budowy', ID, 'paczka', pakiet.NAZWA_PACZKI)
        # biezaca.json wskazuje kopię w tym teście
        bz = silnik.biezaca(self.base)
        bz['paczka'] = self.paczka
        silnik.jw(os.path.join(self.base, 'biezaca.json'), bz)
        self.adb = os.path.join(self.t, 'adb')
        os.makedirs(os.path.join(self.adb, 'bin'))
        os.makedirs(os.path.join(self.adb, 'sdcard', 'Download'))
        shutil.copy(os.path.join(TU, 'atrapa_adb.py'), os.path.join(self.adb, 'bin', 'adb'))
        os.chmod(os.path.join(self.adb, 'bin', 'adb'), 0o755)
        self.konf({})
        stare = {k: os.environ.get(k) for k in ('PATH', 'ATRAPA_ADB', 'MAPGEN_BASE')}

        def przywroc():
            for k, v in stare.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.addCleanup(przywroc)
        os.environ['PATH'] = os.path.join(self.adb, 'bin') + os.pathsep + os.environ.get('PATH', '')
        os.environ['ATRAPA_ADB'] = self.adb
        stale = {k: getattr(tablet, k) for k in ('CO_ILE_S', 'ZAPIS_CO_S', 'BEZ_POSTEPU_S')}
        self.addCleanup(lambda: [setattr(tablet, k, v) for k, v in stale.items()])
        self.log = []

    def konf(self, k):
        d = {'urzadzenia': TABLET, 'wolne_kb': 4 << 20}
        d.update(k)
        with open(os.path.join(self.adb, 'konf.json'), 'w') as f:
            json.dump(d, f)

    def wywolania(self):
        try:
            with open(os.path.join(self.adb, 'wywolania.jsonl')) as f:
                return [json.loads(x) for x in f]
        except OSError:
            return []

    def na_tablecie(self, nazwa):
        return os.path.join(self.adb, 'sdcard', 'Download', nazwa)

    def wyslij(self, **kw):
        return tablet.wyslij(self.base, log=self.log.append, **kw)

    def wysylka(self):
        return pakiet.wczytaj_json(os.path.join(self.base, 'wysylka.json'))

    def sprawdz_dotykal_tylko_swoich(self):
        w = self.wywolania()
        self.assertFalse([x for x in w if 'naruszenie' in x], w)
        dozwolone = {CEL, CEL + '.part', '/sdcard/Download'}
        for x in w:
            if x.get('args', [None])[0] in ('push', 'shell'):
                self.assertEqual(SERIAL, x['serial'], x)          # zawsze adb -s <numer>
            for s in x.get('shell') or []:
                if s.startswith('/'):
                    self.assertIn(s, dozwolone, x)
            if x.get('args', [None])[0] == 'push':
                self.assertEqual(CEL + '.part', x['args'][2])


class TestParsowanie(unittest.TestCase):
    def test_adb_devices(self):
        u = tablet.parsuj_urzadzenia(
            '* daemon not running; starting now at tcp:5037\n* daemon started successfully\nList of devices attached\n'
            'R52N50ABCDEF           device usb:1-1 product:t797 model:SM_T797 device:t797 transport_id:3\n'
            '192.168.1.50:5555      unauthorized transport_id:4\nemulator-5554\toffline\n'
            '0123456789ABCDEF       no permissions (user in plugdev group; are your udev rules wrong?); see [http://d.android.com/x]\n\n')
        self.assertEqual([x['serial'] for x in u], ['R52N50ABCDEF', '192.168.1.50:5555', 'emulator-5554', '0123456789ABCDEF'])
        self.assertEqual([x['stan'] for x in u], ['device', 'unauthorized', 'offline', 'brak_uprawnien'])
        self.assertEqual(u[0]['model'], 'SM_T797')
        self.assertEqual(tablet.parsuj_urzadzenia('List of devices attached\n\n'), [])

    def test_wybor_tabletu(self):
        dev = {'serial': 'R52N50ABCDEF', 'stan': 'device', 'model': 'SM_T797'}
        una = {'serial': 'X1', 'stan': 'unauthorized', 'model': None}
        off = {'serial': 'X2', 'stan': 'offline', 'model': None}
        self.assertEqual(tablet.wybierz_tablet([dev])['serial'], 'R52N50ABCDEF')
        for urz, serial, tekst in (([], None, 'brak tabletu: podłącz T797 kablem albo włącz adb po Wi-Fi'),
                                   ([una], None, 'tablet nie zezwolił na debugowanie USB — potwierdź na ekranie tabletu'),
                                   ([off], None, 'offline'),
                                   ([dev, una], None, 'widać 2 urządzenia'),
                                   ([dev], 'INNY', 'tabletu INNY nie widać'),
                                   ([dev, una], 'X1', 'nie zezwolił')):
            with self.assertRaises(tablet.BladTabletu) as e:
                tablet.wybierz_tablet(urz, serial)
            self.assertEqual(e.exception.kod, 6)
            self.assertIn(tekst, str(e.exception))
        self.assertEqual(tablet.wybierz_tablet([dev, una], 'R52N50ABCDEF')['serial'], 'R52N50ABCDEF')
        self.assertEqual(tablet.opis_tabletu(dev), 'SM T797/R52N…EF')

    def test_df_i_stat(self):
        self.assertEqual(tablet.parsuj_df('Filesystem     1K-blocks     Used Available Use% Mounted on\n'
                                          '/dev/fuse       52564972 12345678  40219294  24% /storage/emulated\n'), 40219294 * 1024)
        # długa nazwa systemu plików w osobnym wierszu (busybox)
        self.assertEqual(tablet.parsuj_df('Filesystem 1K-blocks Used Available Use% Mounted on\n/dev/block/very/long/name\n'
                                          '  1000 10 990 1% /sdcard\n'), 990 * 1024)
        self.assertIsNone(tablet.parsuj_df('Filesystem  Size  Used  Free  Blksize\n/storage/emulated  25.2G  10.1G  15.1G  4096'))
        self.assertIsNone(tablet.parsuj_df(''))
        self.assertEqual(tablet.parsuj_stat_f('1000 4096\n'), 4096000)
        self.assertIsNone(tablet.parsuj_stat_f('stat: bad option'))

    def test_sciezki_tylko_z_id_budowy(self):
        self.assertEqual(tablet.sciezki_na_tablecie(ID), (CEL, CEL + '.part'))
        for zly in ('20261218-09315', '../../x', '20261218-093153;rm -rf /', "2026'1218-093153", '٢٠٢٦١٢١٨-٠٩٣١٥٣', None):
            with self.assertRaises(tablet.BladTabletu):
                tablet.sciezki_na_tablecie(zly)
        with self.assertRaises(tablet.BladTabletu):
            tablet.q('/sdcard/Download/a b')
        with self.assertRaises(tablet.BladTabletu):
            tablet.q('/data/local/tmp/x')


class TestWysylka(Baza):
    def test_wyslano_i_suma_zgodna(self):
        self.konf({'push_postep': True})
        self.assertEqual(self.wyslij(), 0, self.log)
        cel = self.na_tablecie(os.path.basename(CEL))
        self.assertEqual(pakiet.sha_pliku(cel), pakiet.sha_pliku(self.paczka))
        self.assertFalse(os.path.exists(cel + '.part'))
        w = self.wysylka()
        self.assertEqual((w['stan'], w['procent'], w['budowa'], w['plik']), ('wyslano', 100, ID, CEL))
        self.assertEqual(w['bytes'], os.path.getsize(self.paczka))
        self.assertEqual(w['tablet'], 'SM T797/R52N…EF')
        for k in ('stan', 'budowa', 'plik', 'procent', 'bytes', 'komunikat', 'czas', 'tablet'):
            self.assertIn(k, w)
        self.sprawdz_dotykal_tylko_swoich()
        self.assertEqual(1, len([x for x in self.wywolania() if x.get('args', [None])[0] == 'push']))
        # drugi raz: plik już jest i ma zgodną sumę -> 0 bez kopiowania
        self.assertEqual(self.wyslij(), 0)
        self.assertEqual(1, len([x for x in self.wywolania() if x.get('args', [None])[0] == 'push']))
        self.assertIn('już jest na tablecie', self.wysylka()['komunikat'])
        self.assertIsNone(tablet.kto_wysyla(self.base))

    def test_inny_plik_o_tej_nazwie_jest_nadpisany(self):
        with open(self.na_tablecie(os.path.basename(CEL)), 'wb') as f:
            f.write(b'x' * os.path.getsize(self.paczka))      # ten sam rozmiar, inna treść
        self.assertEqual(self.wyslij(), 0)
        self.assertEqual(pakiet.sha_pliku(self.na_tablecie(os.path.basename(CEL))), pakiet.sha_pliku(self.paczka))

    def test_brak_tabletu(self):
        self.konf({'urzadzenia': []})
        self.assertEqual(self.wyslij(), 6)
        w = self.wysylka()
        self.assertEqual(w['stan'], 'blad')
        self.assertEqual(w['komunikat'], 'brak tabletu: podłącz T797 kablem albo włącz adb po Wi-Fi')

    def test_nieautoryzowany(self):
        self.konf({'urzadzenia': [{'serial': SERIAL, 'stan': 'unauthorized'}]})
        self.assertEqual(self.wyslij(), 6)
        self.assertEqual(self.wysylka()['komunikat'], 'tablet nie zezwolił na debugowanie USB — potwierdź na ekranie tabletu')

    def test_offline(self):
        self.konf({'urzadzenia': [{'serial': SERIAL, 'stan': 'offline'}]})
        self.assertEqual(self.wyslij(), 6)
        self.assertIn('offline', self.wysylka()['komunikat'])

    def test_dwa_urzadzenia(self):
        self.konf({'urzadzenia': TABLET + [{'serial': 'TELEFON1234', 'stan': 'device', 'model': 'Pixel_8'}]})
        self.assertEqual(self.wyslij(), 6)
        self.assertIn('tablet_serial', self.wysylka()['komunikat'])
        self.assertFalse([x for x in self.wywolania() if x.get('args', [None])[0] == 'push'])
        self.assertEqual(self.wyslij(serial=SERIAL), 0)
        self.sprawdz_dotykal_tylko_swoich()
        # numer z params.json
        os.remove(self.na_tablecie(os.path.basename(CEL)))
        P = silnik.wczytaj_params(self.base)
        P['tablet_serial'] = SERIAL
        self.assertEqual(tablet.wyslij(self.base, log=self.log.append, params=P), 0)

    def test_za_malo_miejsca(self):
        self.konf({'wolne_kb': 512 << 10})     # 512 MB < paczka + 1 GB
        self.assertEqual(self.wyslij(), 2)
        self.assertIn('za mało miejsca na tablecie', self.wysylka()['komunikat'])
        self.assertFalse([x for x in self.wywolania() if x.get('args', [None])[0] == 'push'])

    def test_stary_df_zapasowo_stat_f(self):
        self.konf({'df': 'stary'})
        self.assertEqual(self.wyslij(), 0, self.log)
        self.assertTrue([x for x in self.wywolania() if (x.get('shell') or [])[:2] == ['stat', '-f']])

    def test_przerwane_kopiowanie(self):
        self.konf({'push': 'przerwij'})
        self.assertEqual(self.wyslij(), 2)
        w = self.wysylka()
        self.assertEqual(w['stan'], 'blad')
        self.assertIn('adb push przerwane', w['komunikat'])
        self.assertIn('Broken pipe', w['komunikat'])
        self.assertFalse(os.path.exists(self.na_tablecie(os.path.basename(CEL)) + '.part'))
        self.assertFalse(os.path.exists(self.na_tablecie(os.path.basename(CEL))))
        self.sprawdz_dotykal_tylko_swoich()

    def test_suma_niezgodna(self):
        self.konf({'sha_zly': True})
        self.assertEqual(self.wyslij(), 2)
        self.assertIn('suma SHA-256 na tablecie', self.wysylka()['komunikat'])
        self.assertEqual(os.listdir(os.path.join(self.adb, 'sdcard', 'Download')), [])
        self.sprawdz_dotykal_tylko_swoich()

    def test_toybox_sha256sum(self):
        self.konf({'brak_sha256sum': True})
        self.assertEqual(self.wyslij(), 0, self.log)
        self.assertTrue([x for x in self.wywolania() if len(x.get('args') or []) > 1 and 'toybox sha256sum' in x['args'][1]])

    def test_postep_z_rozmiaru_na_tablecie(self):
        tablet.CO_ILE_S = 0.05
        tablet.ZAPIS_CO_S = 0.0
        self.konf({'push_wolno_s': 0.15})       # bez procentów w wyjściu adb (jak przez rurę)
        widziane = []
        stop = threading.Event()

        def patrz():
            while not stop.is_set():
                w = self.wysylka()
                if w and w.get('stan') == 'trwa':
                    widziane.append(w.get('procent'))
                time.sleep(0.02)
        t = threading.Thread(target=patrz)
        t.start()
        try:
            self.assertEqual(self.wyslij(), 0)
        finally:
            stop.set()
            t.join()
        self.assertTrue([p for p in widziane if p and 0 < p < 100], widziane)

    def test_kopiowanie_stoi(self):
        tablet.CO_ILE_S = 0.1
        tablet.BEZ_POSTEPU_S = 1.0
        self.konf({'push': 'stoj'})
        t0 = time.time()
        self.assertEqual(self.wyslij(), 2)
        self.assertLess(time.time() - t0, 30)
        self.assertIn('stoi', self.wysylka()['komunikat'])
        self.assertFalse(os.path.exists(self.na_tablecie(os.path.basename(CEL)) + '.part'))

    def test_druga_wysylka_zajete(self):
        b = tablet.Blokada(os.path.join(self.base, '.wysylka.lock'))
        self.assertTrue(b.zajmij({'pid': 1, 'budowa': ID}))
        try:
            self.assertEqual(self.wyslij(), 4)
            self.assertEqual(tablet.kto_wysyla(self.base), {'pid': 1, 'budowa': ID})
        finally:
            b.zwolnij()
        self.assertEqual(self.wywolania(), [])

    def test_niepodpisana_paczka_nie_jest_wysylana(self):
        os.remove(os.path.join(os.path.dirname(self.paczka), pakiet.RAPORT_PODPISU))
        self.assertEqual(self.wyslij(), 2)
        self.assertIn('Podpisz paczkę', self.wysylka()['komunikat'])
        self.assertEqual(self.wywolania(), [])

    def test_brak_biezacej(self):
        os.remove(os.path.join(self.base, 'biezaca.json'))
        self.assertEqual(self.wyslij(), 2)
        self.assertEqual(self.wywolania(), [])

    def test_przerwana_wysylka_w_stanie(self):
        silnik.jw(os.path.join(self.base, 'wysylka.json'), {'stan': 'trwa', 'budowa': ID, 'plik': CEL, 'procent': 40, 'komunikat': 'x', 'czas': 't'})
        t = tablet.stan_tabletu(self.base, silnik.biezaca(self.base))
        self.assertEqual(t['stan'], 'blad')
        self.assertIn('przerwana', t['komunikat'])
        # wysyłka innej (starej) paczki nie jest pokazywana przy bieżącej
        silnik.jw(os.path.join(self.base, 'wysylka.json'), {'stan': 'wyslano', 'budowa': '20261201-000000', 'procent': 100})
        self.assertEqual(tablet.stan_tabletu(self.base, silnik.biezaca(self.base))['stan'], 'brak')


class TestPolecenieSend(Baza):
    """mapgen.py send w osobnym procesie: kody wyjścia i pola stan.json (tablet, decyzja po podpisie)."""

    def run_(self, *args):
        e = dict(os.environ, MAPGEN_BASE=self.base, PYTHONDONTWRITEBYTECODE='1')
        r = subprocess.run([sys.executable, os.path.join(MAPGEN, 'mapgen.py')] + list(args), env=e, capture_output=True, timeout=120)
        return r.returncode, r.stdout.decode('utf-8', 'replace') + r.stderr.decode('utf-8', 'replace')

    def stan(self):
        return pakiet.wczytaj_json(os.path.join(self.base, 'stan.json'))

    def test_send_kody_i_stan(self):
        self.konf({'urzadzenia': []})
        kod, out = self.run_('send')
        self.assertEqual(kod, 6, out)
        self.assertIn('brak tabletu', out)
        d = self.stan()
        self.assertEqual(d['tablet']['stan'], 'blad')
        self.assertEqual(d['status'], 'gotowa_do_publikacji')
        self.assertTrue(d['paczka']['podpisana'])
        self.assertIn('podpisana, gotowa do wysłania na tablet; nie jest przeznaczona do publikacji dla kolegów', d['decyzja'])
        self.konf({})
        kod, out = self.run_('send', '--serial', SERIAL)
        self.assertEqual(kod, 0, out)
        d = self.stan()
        self.assertEqual((d['tablet']['stan'], d['tablet']['procent'], d['tablet']['plik']), ('wyslano', 100, CEL))
        self.assertIn('jest już na tablecie', d['decyzja'])
        for k in ('tablet', 'budowy', 'dysk'):
            self.assertIn(k, d)
        self.assertEqual(d['budowy'][0]['id'], ID)
        self.assertTrue(d['budowy'][0]['biezaca'] and d['budowy'][0]['podpisana'])
        self.assertFalse(os.path.exists(os.path.join(MAPGEN, '__pycache__')))


class TestPoPrzegladzie(Baza):
    """Przegląd niezależny 18.12 (etap 2)."""

    def test_urzadzenie_po_wifi_o_numerze_adb_nie_jest_pomijane(self):
        wifi = 'adb-R52N50ABCDEF-AbCdEf._adb-tls-connect._tcp.'
        u = tablet.parsuj_urzadzenia(
            "adb server version (41) doesn't match this client (39); killing...\n* daemon started successfully\n"
            'List of devices attached\n'
            '%s device product:gts9fe model:SM_T797 device:gts9fe transport_id:2\n'
            'TELEFON1234            device usb:1-1 product:x model:Pixel_8 device:x transport_id:1\n\n' % wifi)
        self.assertEqual([x['serial'] for x in u], [wifi, 'TELEFON1234'])
        with self.assertRaises(tablet.BladTabletu) as e:          # dwa urządzenia: bez numeru paczka nie idzie na żadne
            tablet.wybierz_tablet(u)
        self.assertEqual(e.exception.kod, 6)
        self.assertEqual(tablet.wybierz_tablet(u, wifi)['model'], 'SM_T797')
        self.assertEqual(tablet.parsuj_urzadzenia('adb: no devices/emulators found\n'), [])

    def test_zly_plik_pod_koncowa_nazwa_nie_zostaje_po_nieudanym_kopiowaniu(self):
        cel = self.na_tablecie(os.path.basename(CEL))
        with open(cel, 'wb') as f:
            f.write(b'x' * os.path.getsize(self.paczka))      # ten sam rozmiar, inna treść
        self.konf({'push': 'przerwij'})
        self.assertEqual(self.wyslij(), 2)
        self.assertFalse(os.path.exists(cel))
        self.assertFalse(os.path.exists(cel + '.part'))
        self.sprawdz_dotykal_tylko_swoich()
        with self.assertRaises(tablet.BladTabletu):
            tablet.usun_zly_cel(None, '/sdcard/Download/inny.zip')
        with self.assertRaises(tablet.BladTabletu):
            tablet.usun_zly_cel(None, CEL + '.part/../x.zip')

    def test_sprawdzanie_blokady_nie_daje_kodu_4(self):
        # kto_wysyla() i agent map zajmują .wysylka.lock na ułamek sekundy; prawdziwa wysyłka nie może wtedy skończyć się kodem 4
        import fcntl
        import threading
        p = os.path.join(self.base, '.wysylka.lock')
        open(p, 'a').close()
        fd = os.open(p, os.O_RDONLY)
        fcntl.flock(fd, fcntl.LOCK_EX)
        t = threading.Timer(0.12, lambda: (fcntl.flock(fd, fcntl.LOCK_UN), os.close(fd)))
        t.start()
        try:
            self.assertEqual(self.wyslij(), 0, self.log)
        finally:
            t.join()

    def test_limity_czasu_krotsze_niz_limit_agenta(self):
        # agent map (lokalne-ai, apex_mapy_graph2._wyslij_praca) przerywa `send` po 4 h; mapgen musi skończyć sam wcześniej
        self.assertLess(tablet.MAKS_PUSH_S + tablet.SHA_S + 600, 4 * 3600)


if __name__ == '__main__':
    unittest.main()
