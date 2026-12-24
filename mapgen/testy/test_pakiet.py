"""Testy pakiet.py: układ końcowy, walidacja, podpis (klucz testowy P-256), zgodność release.json z dawnym MAKE-RELEASE.py.
Uruchomienie z katalogu repozytorium: python3 -m unittest discover -s mapgen/testy -v"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

sys.dont_write_bytecode = True
TU = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(TU), TU]

import pakiet  # noqa: E402
import pomoc  # noqa: E402

HASLO = 'test-haslo-jednorazowe'
ZGODA = 'ADRIAN-20261217-TEST-01'
STARY = os.path.join(TU, 'wzorzec', 'MAKE-RELEASE-stary.py')


def _zapisz(p, b):
    with open(p, 'wb') as f:
        f.write(b)


def _czlonkowie(z):
    with zipfile.ZipFile(z) as zf:
        return {i.filename: zf.read(i.filename) for i in zf.infolist()}


class TestPakiet(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kl_dir = tempfile.mkdtemp(prefix='mapgen-klucz-')
        cls.key = pomoc.klucz_testowy(cls.kl_dir, HASLO)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.kl_dir, ignore_errors=True)

    def setUp(self):
        self.t = tempfile.mkdtemp(prefix='mapgen-pakiet-')
        self.op = pomoc.operator_atrapa(os.path.join(self.t, 'operator'))
        self.lab = pomoc.zrob_lab_zip(os.path.join(self.t, 'lab.zip'))

    def tearDown(self):
        shutil.rmtree(self.t, ignore_errors=True)

    def _zloz(self, nazwa='paczka', **kw):
        d = os.path.join(self.t, nazwa)
        rap = pakiet.zloz(kw.pop('lab', self.lab), d, kw.pop('approval_id', ZGODA), **kw)
        return d, rap

    def test_zloz_waliduj_podpisz_dobre_haslo(self):
        d, rap = self._zloz()
        names = set(_czlonkowie(os.path.join(d, pakiet.NAZWA_PACZKI)))
        self.assertIn('manifest.json', names)
        self.assertIn('core/g_1.ntg2', names)
        self.assertNotIn('release.json', names)
        self.assertFalse(any(n.startswith('offline-map/') or n.startswith('evidence/') for n in names))
        m = json.loads(_czlonkowie(os.path.join(d, pakiet.NAZWA_PACZKI))['manifest.json'])
        cm = json.loads(_czlonkowie(os.path.join(d, pakiet.NAZWA_PACZKI))['core/manifest.json'])
        self.assertEqual(m['release_approval_id'], ZGODA)
        self.assertEqual(m['role'], 'RELEASE_CANDIDATE')
        self.assertFalse(m['publication_authorized'])
        self.assertEqual(m['built'], '2026-12-10')
        self.assertTrue(m['cartography_generation_id'])
        self.assertEqual(cm['cartography_generation_id'], m['cartography_generation_id'])
        R = pakiet.waliduj(d, self.op, approval_id=ZGODA, integration_only=True)
        self.assertEqual(R['technical_validation'], 'PASS', json.dumps(R['checks'], indent=1))
        self.assertEqual(R['files_sha256'], rap['files_sha256'])
        rep = pakiet.podpisz(d, self.key, rap['files_sha256'], ZGODA, True, zrodla={'osm': '2026-12-07', 'overture': '2026-11-18.0'},
                             haslo=HASLO, archive_sha256_oczekiwany=rap['archive_sha256'])
        self.assertTrue(rep['signature_verified'])
        self.assertEqual(rep['files_sha256'], rap['files_sha256'])
        self.assertIsNone(pakiet.sprawdz_podpisana(d, self.key))
        cz = _czlonkowie(os.path.join(d, pakiet.NAZWA_PACZKI))
        rj = json.loads(cz['release.json'])
        self.assertEqual(rj['sources'], {'osm': '2026-12-07', 'overture': '2026-11-18.0'})
        self.assertEqual(rj['files_sha256'], pakiet.files_hash([(n, len(b), hashlib.sha256(b).hexdigest()) for n, b in cz.items()
                                                                if n not in ('release.json', 'release.sig')]))
        # druga próba podpisu tej samej paczki: odmowa, nic nie nadpisane
        przed = pakiet.sha_pliku(os.path.join(d, pakiet.NAZWA_PACZKI))
        with self.assertRaises(pakiet.BladPakietu):
            pakiet.podpisz(d, self.key, rap['files_sha256'], ZGODA, True, haslo=HASLO)
        self.assertEqual(przed, pakiet.sha_pliku(os.path.join(d, pakiet.NAZWA_PACZKI)))
        # ponowne złożenie do katalogu z podpisaną paczką: odmowa
        with self.assertRaises(pakiet.BladPakietu):
            pakiet.zloz(self.lab, d, ZGODA)

    def test_zle_haslo_kod_5_paczka_bez_zmian(self):
        d, rap = self._zloz()
        pkg = os.path.join(d, pakiet.NAZWA_PACZKI)
        przed = pakiet.sha_pliku(pkg)
        with self.assertRaises(pakiet.BladPakietu) as cm:
            pakiet.podpisz(d, self.key, rap['files_sha256'], ZGODA, True, haslo='zle-haslo')
        self.assertEqual(cm.exception.kod, 5)
        self.assertEqual(przed, pakiet.sha_pliku(pkg))
        self.assertFalse(os.path.exists(os.path.join(d, pakiet.RAPORT_PODPISU)))
        self.assertFalse([n for n in os.listdir(d) if n.startswith('.podpis-')])

    def test_zmieniona_paczka_odmowa(self):
        d, rap = self._zloz()
        pkg = os.path.join(d, pakiet.NAZWA_PACZKI)
        cz = _czlonkowie(pkg)
        cz['poi.json'] = b'[{"name":"podmienione"}]'
        with zipfile.ZipFile(pkg, 'w') as z:
            for n, b in cz.items():
                z.writestr(n, b)
        with self.assertRaises(pakiet.BladPakietu) as e:
            pakiet.podpisz(d, self.key, rap['files_sha256'], ZGODA, True, haslo=HASLO)
        self.assertEqual(e.exception.kod, 2)
        self.assertIn('files_sha256', str(e.exception))
        self.assertNotIn('release.json', _czlonkowie(pkg))
        # zmieniony sam ZIP (ta sama treść, inna suma archiwum) przy podanej sumie z biezaca.json: też odmowa
        d2, rap2 = self._zloz('paczka2')
        with open(os.path.join(d2, pakiet.NAZWA_PACZKI), 'ab') as f:
            f.write(b'\0')
        with self.assertRaises(pakiet.BladPakietu):
            pakiet.podpisz(d2, self.key, rap2['files_sha256'], ZGODA, True, haslo=HASLO, archive_sha256_oczekiwany=rap2['archive_sha256'])

    def test_inne_params_niz_w_paczce_odmowa(self):
        d, rap = self._zloz()
        with self.assertRaises(pakiet.BladPakietu):
            pakiet.podpisz(d, self.key, rap['files_sha256'], 'INNA-ZGODA', True, haslo=HASLO)
        with self.assertRaises(pakiet.BladPakietu):
            pakiet.podpisz(d, self.key, rap['files_sha256'], ZGODA, False, haslo=HASLO)

    def test_files_sha256_algorytm_i_stabilnosc(self):
        items = [('b', 2, 'x' * 64), ('Ą', 1, 'y' * 64), ('a/z', 3, 'z' * 64)]
        oczek = hashlib.sha256(('a/z\t3\t%s\nb\t2\t%s\nĄ\t1\t%s\n' % ('z' * 64, 'x' * 64, 'y' * 64)).encode('utf-8')).hexdigest()
        self.assertEqual(pakiet.files_hash(items), oczek)
        self.assertEqual(pakiet.files_hash(list(reversed(items))), oczek)
        _, r1 = self._zloz('p1')
        _, r2 = self._zloz('p2')
        self.assertEqual(r1['files_sha256'], r2['files_sha256'])
        self.assertEqual(r1['cartography_generation_id'], r2['cartography_generation_id'])

    def test_zip_slip_odmowa(self):
        lab = pomoc.zrob_lab_zip(os.path.join(self.t, 'zly.zip'), dodatkowe={'offline-map/../../evil.txt': b'x'})
        with self.assertRaises(pakiet.BladPakietu) as e:
            self._zloz(lab=lab)
        self.assertIn('ścieżka', str(e.exception))
        self.assertFalse(os.path.exists(os.path.join(self.t, 'paczka', pakiet.NAZWA_PACZKI)))
        for zla in ('/abs', 'a\\b', 'a/./b', 'C:x', '', 'a//b'):
            self.assertFalse(pakiet.sciezka_bezpieczna(zla), zla)
        self.assertTrue(pakiet.sciezka_bezpieczna('core/g_1.ntg2'))

    def test_suma_niezgodna_z_SHA256SUMS_odmowa(self):
        pl = pomoc.pliki_lab()
        lab = os.path.join(self.t, 'zle.zip')
        pomoc.zrob_lab_zip(lab, pl)
        cz = _czlonkowie(lab)
        cz['offline-map/poi.json'] = b'[]'
        with zipfile.ZipFile(lab, 'w') as z:
            for n, b in cz.items():
                z.writestr(n, b)
        with self.assertRaises(pakiet.BladPakietu):
            self._zloz(lab=lab)

    def test_walidacja_wykrywa_braki(self):
        lab = pomoc.zrob_lab_zip(os.path.join(self.t, 'lab2.zip'), pomoc.pliki_lab(sprite_pelny=False))
        d, _ = self._zloz(lab=lab)
        R = pakiet.waliduj(d, self.op, approval_id=ZGODA, integration_only=True)
        self.assertEqual(R['technical_validation'], 'FAIL')
        self.assertEqual(R['checks']['sprite_icons']['status'], 'FAIL')
        self.assertTrue(os.path.isfile(os.path.join(d, pakiet.RAPORT_WALIDACJI)))
        # oczekiwania z params inne niż w paczce
        d2, _ = self._zloz('p3')
        R2 = pakiet.waliduj(d2, self.op, approval_id='INNA', integration_only=True)
        self.assertEqual(R2['checks']['release_flags_consistent']['status'], 'FAIL')

    def test_pliki_dodatkowe(self):
        gid = json.loads(pomoc.pliki_lab()['offline-map/manifest.json'])['graph_generation_id']
        ed = os.path.join(self.t, 'extra')
        os.makedirs(ed)
        fn = 'shortcuts-%s.apxcch' % gid[:16]
        _zapisz(os.path.join(ed, fn), b'skroty')
        _zapisz(os.path.join(ed, 'SHA256.txt'), ('%s  %s\n' % (hashlib.sha256(b'skroty').hexdigest(), fn)).encode())
        d, rap = self._zloz(extra_dir=ed)
        self.assertEqual(rap['extra_files'], [fn])
        self.assertEqual(pakiet.waliduj(d, self.op, ZGODA, True)['technical_validation'], 'PASS')
        _zapisz(os.path.join(ed, 'landmarks-zlygid.apxalt'), b'x')
        with self.assertRaises(pakiet.BladPakietu):
            self._zloz('p4', extra_dir=ed)

    def test_zgodnosc_release_json_z_dawnym_MAKE_RELEASE(self):
        """Ten sam pakiet LAB: dawny MAKE-RELEASE.py build vs zloz()+podpisz(). release.json: te same klucze i wartości
        (poza files_sha256, bo dawny zapisywał cartography_generation_id=null w core/manifest.json), ta sama serializacja."""
        gid = json.loads(pomoc.pliki_lab()['offline-map/manifest.json'])['graph_generation_id']
        ed = os.path.join(self.t, 'extra')
        os.makedirs(ed)
        _zapisz(os.path.join(ed, 'landmarks-%s.apxalt' % gid[:16]), b'punkty')
        stary_out = os.path.join(self.t, 'stary')
        r = subprocess.run([sys.executable, '-B', STARY, 'build', self.lab, stary_out, '--approval-id', ZGODA, '--key', self.key,
                            '--passin-stdin', '--osm-date', '2026-12-07', '--overture-release', '2026-11-18.0', '--extra-dir', ed],
                           input=(HASLO + '\n').encode(), capture_output=True)
        self.assertEqual(r.returncode, 0, r.stdout.decode() + r.stderr.decode())
        d, rap = self._zloz(extra_dir=ed)
        snap = json.loads(pomoc.pliki_lab()['evidence/poi-snapshot.json'])
        zr = pakiet.oznacz_zrodla(snap, {})
        self.assertEqual(zr, {'osm': '2026-12-07', 'overture': '2026-11-18.0'})
        pakiet.podpisz(d, self.key, rap['files_sha256'], ZGODA, True, zrodla=zr, haslo=HASLO)
        st = _czlonkowie(os.path.join(stary_out, 'APEX-MAP-POLAND-GRAPH2-RC.zip'))
        nw = _czlonkowie(os.path.join(d, pakiet.NAZWA_PACZKI))
        rs, rn = json.loads(st['release.json']), json.loads(nw['release.json'])
        self.assertEqual(sorted(rs), sorted(rn))
        for k in rs:
            if k != 'files_sha256':
                self.assertEqual(rs[k], rn[k], k)
        # serializacja jak dawniej (indent=1, sort_keys, ensure_ascii=False)
        self.assertEqual(nw['release.json'], json.dumps(rn, ensure_ascii=False, indent=1, sort_keys=True).encode())
        self.assertEqual(st['release.json'], json.dumps(rs, ensure_ascii=False, indent=1, sort_keys=True).encode())
        # treść paczki: identyczna poza core/manifest.json (tylko cartography_generation_id) i podpisem
        self.assertEqual(set(st), set(nw))
        for n in st:
            if n in ('release.json', 'release.sig', 'core/manifest.json'):
                continue
            self.assertEqual(st[n], nw[n], n)
        cs, cn = json.loads(st['core/manifest.json']), json.loads(nw['core/manifest.json'])
        self.assertIsNone(cs.get('cartography_generation_id'))
        cs.pop('cartography_generation_id'), cn.pop('cartography_generation_id')
        self.assertEqual(cs, cn)
        # files_sha256 dawnego algorytmu na paczce dawnej = jej release.json
        self.assertEqual(rs['files_sha256'], pakiet.files_sha256_zip(os.path.join(stary_out, 'APEX-MAP-POLAND-GRAPH2-RC.zip')))
        # release-report.json: te same pola
        rrs = pakiet.wczytaj_json(os.path.join(stary_out, 'release-report.json'))
        rrn = pakiet.wczytaj_json(os.path.join(d, pakiet.RAPORT_PODPISU))
        self.assertEqual(sorted(rrs), sorted(rrn))
        for k in ('archive', 'graph_generation_id', 'release_approval_id', 'integration_only', 'files', 'signature_verified'):
            self.assertEqual(rrs[k], rrn[k], k)
        # dowody: te same pliki (+ LAB-SHA256SUMS do walidacji)
        es = _czlonkowie(os.path.join(stary_out, 'APEX-MAP-POLAND-GRAPH2-RC-EVIDENCE.zip'))
        en = _czlonkowie(os.path.join(d, pakiet.NAZWA_DOWODOW))
        self.assertEqual(set(en) - set(es), {pakiet.LAB_SUMY_W_DOWODACH})
        for n in es:
            self.assertEqual(es[n], en[n], n)


if __name__ == '__main__':
    unittest.main()
