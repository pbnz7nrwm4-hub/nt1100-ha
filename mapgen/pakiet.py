#!/usr/bin/env python3
"""Paczka mapy GRAPH2 w kontrakcie Apex 1.0.3 (mapgen 2, KONTRAKT.md p. 6). Python 3.9+, tylko biblioteka standardowa + openssl.

Trzy kroki, rozdzielone (dawniej jeden MAKE-RELEASE.py build):
  zloz()     etap 11: z pakietu LAB (wynik assemble.py) układ końcowy (manifest.json i pliki mapy w katalogu głównym,
             wszystkie flagi i release_approval_id z params) BEZ release.json/release.sig + osobny ZIP dowodów.
             Nic nie podmienia w treści (style, poi.json, ciekawe.json powstają u źródła w etapach 8–10).
  waliduj()  etap 12: kontrole dawnego VALIDATE-PACKAGE-RC.py na paczce końcowej -> VALIDATION.json.
  podpisz()  polecenie sign: liczy files_sha256, porównuje z biezaca.json, release.json w dotychczasowym schemacie,
             podpis ECDSA P-256 (openssl), dopisanie do ZIP-a, weryfikacja kluczem publicznym, release-report.json.

Hasło klucza: tylko stdin openssl (-passin stdin) albo pytanie openssl w terminalu; nigdy argumenty, plik, dziennik.
Dodatkowo: python3 pakiet.py genkey [--key ŚCIEŻKA] (jak dawne MAKE-RELEASE.py genkey)."""
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import zipfile

CONTRACT = 'apex-map-d1-graph/2.0'
NAZWA_LAB = 'APEX-MAP-POLAND-GRAPH2-LAB-NOT_FOR_NAVIGATION.zip'
NAZWA_PACZKI = 'APEX-MAP-POLAND-GRAPH2-RC.zip'
NAZWA_DOWODOW = 'APEX-MAP-POLAND-GRAPH2-RC-EVIDENCE.zip'
LAB_SUMY_W_DOWODACH = 'LAB-SHA256SUMS'
RAPORT_SKLADANIA = 'SKLADANIE.json'
RAPORT_WALIDACJI = 'VALIDATION.json'
RAPORT_PODPISU = 'release-report.json'
DATA_DODATKOWYCH = (2026, 12, 16, 0, 0, 0)
ZGODA_RE = r'[A-Za-z0-9._:-]{1,128}'
# pola manifest.json wymagane przez bramkę Apex (dawne REQ z MAKE-RELEASE.py)
REQ = ('core', 'tiles', 'style', 'built', 'region', 'poi_generation_id', 'cartography_generation_id', 'bbox_wsen', 'build_provenance',
       'unresolved_release_blockers', 'graph_contract', 'graph_generation_id', 'graph_files', 'required_capabilities', 'source', 'role',
       'integration_authorized', 'publication_authorized')
REQ_MOGA_BYC_PUSTE = ('unresolved_release_blockers', 'integration_authorized', 'publication_authorized')
WYMAGANE_PLIKI = ('manifest.json', 'core/manifest.json', 'map.pmtiles', 'poi.json', 'ciekawe.json', 'style.json', 'style-moto-day.json',
                  'sprite.json', 'sprite.png', 'sprite@2x.json', 'sprite@2x.png')
NIE_URUCHOMIONE = ['native read of GRAPH2 in Apex on T797', 'admin_index_native_search', 'routing legality on device',
                   'Apex APK pin for this graph_generation_id']


class BladPakietu(Exception):
    """Odmowa albo błąd paczki. kod: 2 = odmowa/błąd, 5 = złe hasło klucza."""

    def __init__(self, komunikat, kod=2):
        super().__init__(komunikat)
        self.kod = kod


# ---------- pomocnicze ----------
def sha_strumien(f):
    h = hashlib.sha256()
    for b in iter(lambda: f.read(1 << 22), b''):
        h.update(b)
    return h.hexdigest()


def sha_pliku(path):
    with open(path, 'rb') as f:
        return sha_strumien(f)


def files_hash(items):
    """files_sha256 (kontrakt Apex 1.0.3): sha256 z wierszy "ścieżka\\trozmiar\\tsha256\\n" posortowanych po bajtach UTF-8 ścieżki."""
    h = hashlib.sha256()
    for p, sz, sh in sorted(items, key=lambda x: x[0].encode('utf-8')):
        h.update(('%s\t%d\t%s\n' % (p, sz, sh)).encode('utf-8'))
    return h.hexdigest()


def pozycje_zip(path, pomin=('release.json', 'release.sig')):
    """[(ścieżka, rozmiar, sha256)] członków ZIP-a (bez release.json/release.sig), liczone z rozpakowanej treści."""
    items = []
    with zipfile.ZipFile(path) as z:
        for i in z.infolist():
            if i.filename in pomin or i.filename.endswith('/'):
                continue
            with z.open(i) as f:
                items.append((i.filename, i.file_size, sha_strumien(f)))
    return items


def files_sha256_zip(path):
    return files_hash(pozycje_zip(path))


def zapisz_atomowo(path, dane):
    """Zapis atomowy: plik tymczasowy w tym samym katalogu + fsync + os.replace."""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.' + os.path.basename(path) + '.', suffix='.tmp', dir=d)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(dane)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def zapisz_json(path, obj, indent=1):
    zapisz_atomowo(path, (json.dumps(obj, ensure_ascii=False, indent=indent) + '\n').encode('utf-8'))


def wczytaj_json(path, domyslnie=None):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return domyslnie


def sciezka_bezpieczna(n):
    """Odrzuca ścieżki wychodzące poza katalog (zip slip): bezwzględne, z '..', z '\\', z dyskiem, z pustym albo '.' członem."""
    if not n or n.startswith('/') or '\\' in n or '\x00' in n:
        return False
    czesci = n.rstrip('/').split('/')
    if any(c in ('', '.', '..') for c in czesci):
        return False
    if re.match(r'^[A-Za-z]:', n):
        return False
    return True


def klucz_publiczny(key):
    """Klucz publiczny leży obok prywatnego: wydawca.pem -> wydawca.pub.pem (jak dotąd)."""
    return key[:-4] + '.pub.pem'


# ---------- etap 11: układ końcowy ----------
def zloz(lab_zip, paczka_dir, approval_id, integration_only=True, extra_dir=None, log=None):
    """Z pakietu LAB tworzy paczkę w układzie końcowym (bez release.json/release.sig) i ZIP dowodów w paczka_dir.
    Zwraca raport (zapisany też jako SKLADANIE.json). Wyjątek BladPakietu przy każdej odmowie; nic nie jest wtedy podmieniane."""
    log = log or (lambda t: None)
    if not isinstance(approval_id, str) or not re.fullmatch(ZGODA_RE, approval_id):
        raise BladPakietu('approval_id: dozwolone [A-Za-z0-9._:-], 1-128 znaków (popraw params.json)')
    publication = not integration_only
    os.makedirs(paczka_dir, exist_ok=True)
    pkg = os.path.join(paczka_dir, NAZWA_PACZKI)
    evz = os.path.join(paczka_dir, NAZWA_DOWODOW)
    if os.path.exists(os.path.join(paczka_dir, RAPORT_PODPISU)) or _ma_podpis(pkg):
        raise BladPakietu('paczka w %s jest już podpisana: nie nadpisuję podpisanej paczki (zacznij nową budowę)' % paczka_dir)
    if not os.path.isfile(lab_zip):
        raise BladPakietu('brak pakietu LAB z assemble.py: %s' % lab_zip)
    tmp_pkg = pkg + '.tmp'
    tmp_ev = evz + '.tmp'
    for t in (tmp_pkg, tmp_ev):
        if os.path.exists(t):
            os.remove(t)
    items = []
    gid = {}
    manifest = None
    try:
        with zipfile.ZipFile(lab_zip) as zi:
            infos = zi.infolist()
            names = [i.filename for i in infos]
            if len(names) != len(set(names)):
                raise BladPakietu('pakiet LAB ma zdublowane nazwy plików')
            for n in names:
                if not sciezka_bezpieczna(n):
                    raise BladPakietu('zła ścieżka w pakiecie LAB: %r' % n)
            if 'SHA256SUMS' not in names:
                raise BladPakietu('pakiet LAB bez SHA256SUMS')
            sums_raw = zi.read('SHA256SUMS')
            sums = {}
            for ln in sums_raw.decode('utf-8').splitlines():
                h_, _, n_ = ln.partition('  ')
                if n_:
                    sums[n_] = h_
            brak = [n for n in sums if n not in names]
            if brak:
                raise BladPakietu('SHA256SUMS wymienia pliki, których nie ma w pakiecie LAB: %s' % brak[:3])
            if 'offline-map/map.pmtiles' not in names:
                raise BladPakietu('ODMOWA: brak offline-map/map.pmtiles')
            built = '%04d-%02d-%02d' % zi.getinfo('offline-map/map.pmtiles').date_time[:3]
            if 'evidence/LAB-MANIFEST.json' not in names:
                raise BladPakietu('ODMOWA: brak evidence/LAB-MANIFEST.json')
            lm = json.loads(zi.read('evidence/LAB-MANIFEST.json'))
            gt = lm.get('national_gate_original', {}) or {}
            if not (gt.get('status') == 'PASS' and gt.get('compiler_blockers') == 0 and gt.get('source_missing_members') == 0):
                raise BladPakietu('ODMOWA: bramka nie PASS albo są blokady: %s' % {k: gt.get(k) for k in ('status', 'compiler_blockers', 'source_missing_members')})
            FL = {'lab_status': 'RELEASE_CANDIDATE', 'role': 'RELEASE_CANDIDATE', 'integration_authorized': True, 'publication_authorized': bool(publication),
                  'production_activation_authorized': False, 'release_approval_id': approval_id, 'unresolved_release_blockers': 0, 'graph_contract': CONTRACT}
            # cartography_generation_id: ten sam przepis co dotąd (sumy kafli, stylów i sprite'ów + kod kartografii). Liczony PRZED
            # zapisem obu manifestów (dawniej core/manifest.json dostawał null, bo leży w ZIP-ie przed manifest.json), a każda suma
            # jest niżej sprawdzana z rzeczywistą treścią kopiowaną do paczki: treść końcowa = treść, z której policzono identyfikator.
            pm_m = json.loads(zi.read('offline-map/manifest.json')) if 'offline-map/manifest.json' in names else {}
            src0 = pm_m.get('source') or {}
            carto = hashlib.sha256(json.dumps({
                'pbf_sha256': src0.get('pbf_sha256') if isinstance(src0, dict) else None,
                'tiles_sha256': sums.get('offline-map/map.pmtiles'),
                'styles': {k: v for k, v in sorted(sums.items()) if k.startswith('offline-map/style') or k.startswith('offline-map/sprite')},
                'cartography_code': zi.read('evidence/cartography-code.sha256').decode().strip() if 'evidence/cartography-code.sha256' in names else None},
                sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
            with zipfile.ZipFile(tmp_pkg, 'w', zipfile.ZIP_STORED, allowZip64=True) as zo, \
                    zipfile.ZipFile(tmp_ev, 'w', zipfile.ZIP_STORED, allowZip64=True) as ze:
                for info in infos:
                    n = info.filename
                    if n.endswith('/') or n == 'SHA256SUMS':
                        continue
                    if n not in sums:
                        raise BladPakietu('plik spoza SHA256SUMS w pakiecie LAB: %s' % n)
                    if n.startswith('evidence/'):
                        data = zi.read(n)
                        if hashlib.sha256(data).hexdigest() != sums[n]:
                            raise BladPakietu('suma niezgodna z SHA256SUMS: %s' % n)
                        if n == 'evidence/LAB-MANIFEST.json':
                            d = json.loads(data)
                            d.update(FL)
                            data = json.dumps(d, ensure_ascii=False, indent=1, sort_keys=True).encode()
                        ze.writestr(zipfile.ZipInfo(n[len('evidence/'):], info.date_time), data)
                        continue
                    if not n.startswith('offline-map/'):
                        raise BladPakietu('nieoczekiwany plik w pakiecie LAB: %s' % n)
                    rel = n[len('offline-map/'):]
                    if rel in ('release.json', 'release.sig'):
                        raise BladPakietu('pakiet LAB zawiera %s (oczekiwano paczki bez podpisu)' % rel)
                    if rel in ('manifest.json', 'core/manifest.json'):
                        raw = zi.read(n)
                        if hashlib.sha256(raw).hexdigest() != sums[n]:
                            raise BladPakietu('suma niezgodna z SHA256SUMS: %s' % n)
                        d = json.loads(raw)
                        d.update(FL)
                        d.update({'built': built, 'region': 'Polska', 'not_for_navigation': False, 'production_gate': 'INTEGRATION_ONLY',
                                  'native_runtime': 'NOT_RUN', 'cartography_generation_id': carto})
                        if rel == 'manifest.json' and (d.get('source') or {}).get('kind') != 'osm_pbf':
                            raise BladPakietu('ODMOWA: source.kind=%r, wymagane osm_pbf' % (d.get('source') or {}).get('kind'))
                        if not isinstance(d.get('source'), dict):
                            d['source'] = {}
                        gid[rel] = d.get('graph_generation_id')
                        b = json.dumps(d, ensure_ascii=False, indent=1, sort_keys=True).encode()
                        if rel == 'manifest.json':
                            manifest = d
                        zo.writestr(zipfile.ZipInfo(rel, info.date_time), b)
                        items.append((rel, len(b), hashlib.sha256(b).hexdigest()))
                        continue
                    h = hashlib.sha256()
                    zinf = zipfile.ZipInfo(rel, info.date_time)
                    zinf.compress_type = zipfile.ZIP_STORED
                    sz = 0
                    with zi.open(info) as fi, zo.open(zinf, 'w', force_zip64=True) as fo:
                        for b in iter(lambda: fi.read(1 << 22), b''):
                            h.update(b)
                            sz += len(b)
                            fo.write(b)
                    if h.hexdigest() != sums[n]:
                        raise BladPakietu('suma niezgodna z SHA256SUMS: %s' % n)
                    items.append((rel, sz, h.hexdigest()))
                if manifest is None or 'core/manifest.json' not in gid:
                    raise BladPakietu('ODMOWA: brak offline-map/manifest.json albo offline-map/core/manifest.json')
                g0 = gid.get('manifest.json')
                if not g0 or g0 != gid.get('core/manifest.json'):
                    raise BladPakietu('ODMOWA: graph_generation_id niezgodny: %s %s' % (g0, gid.get('core/manifest.json')))
                if extra_dir:
                    for fn, b, hx in (x for kat in ([extra_dir] if isinstance(extra_dir, str) else extra_dir) for x in _pliki_dodatkowe(kat, g0)):
                        if fn in [i[0] for i in items]:
                            raise BladPakietu('plik dodatkowy %s koliduje z plikiem mapy' % fn)
                        zo.writestr(zipfile.ZipInfo(fn, DATA_DODATKOWYCH), b)
                        items.append((fn, len(b), hx))
                        log('dodatkowy plik w korzeniu: %s %d %s' % (fn, len(b), hx[:12]))
                miss = [k for k in REQ if manifest.get(k) in (None, '', [], {}) and k not in REQ_MOGA_BYC_PUSTE]
                src_ = manifest.get('source') or {}
                miss += ['source.' + k for k in ('id', 'time_zone', 'tzdb_version', 'pbf_sha256') if not src_.get(k)]
                if manifest.get('not_for_navigation') is True:
                    miss.append('not_for_navigation=true w RC')
                if manifest.get('role') != 'RELEASE_CANDIDATE':
                    miss.append('role')
                if miss:
                    raise BladPakietu('ODMOWA: manifest.json bez/niepoprawne pola: ' + ', '.join(miss))
                # poi_generation_id: z migawki POI, z której (od mapgen 2) u źródła powstaje poi.json; musi się zgadzać z migawką w dowodach
                if 'evidence/poi-snapshot.json' in names:
                    snap = json.loads(zi.read('evidence/poi-snapshot.json'))
                    if snap.get('poi_generation_id') != manifest.get('poi_generation_id'):
                        raise BladPakietu('ODMOWA: poi_generation_id w manifest.json (%s) inny niż w poi-snapshot.json (%s)'
                                          % (manifest.get('poi_generation_id'), snap.get('poi_generation_id')))
                ze.writestr(zipfile.ZipInfo(LAB_SUMY_W_DOWODACH, zi.getinfo('SHA256SUMS').date_time), sums_raw)
        fs = files_hash(items)
        # kontrola po zapisie: rozpakowane pliki -> files_sha256
        if files_sha256_zip(tmp_pkg) != fs:
            raise BladPakietu('files_sha256 po zapisie niezgodny (uszkodzony zapis paczki)')
        with zipfile.ZipFile(tmp_ev) as zc:
            if zc.testzip() is not None:
                raise BladPakietu('ZIP dowodów uszkodzony po zapisie')
        os.replace(tmp_ev, evz)
        os.replace(tmp_pkg, pkg)
    except BaseException:
        for t in (tmp_pkg, tmp_ev):
            if os.path.exists(t):
                os.remove(t)
        raise
    rap = {'archive': NAZWA_PACZKI, 'archive_sha256': sha_pliku(pkg), 'files_sha256': fs, 'files': len(items),
           'graph_generation_id': gid['manifest.json'], 'cartography_generation_id': carto, 'poi_generation_id': manifest.get('poi_generation_id'),
           'release_approval_id': approval_id, 'integration_only': not publication, 'built': built,
           'evidence': NAZWA_DOWODOW, 'evidence_sha256': sha_pliku(evz), 'lab_zip_sha256': sha_pliku(lab_zip),
           'extra_files': sorted(i[0] for i in items if '/' not in i[0] and (i[0].endswith('.apxcch') or i[0].endswith('.apxalt')))}
    zapisz_json(os.path.join(paczka_dir, RAPORT_SKLADANIA), rap)
    log('paczka złożona: %s (%d plików, files_sha256 %s)' % (pkg, len(items), fs[:16]))
    return rap


def _ma_podpis(pkg):
    if not os.path.isfile(pkg):
        return False
    try:
        with zipfile.ZipFile(pkg) as z:
            n = set(z.namelist())
        return 'release.json' in n or 'release.sig' in n
    except zipfile.BadZipFile:
        return False


def tozsamosc_dodatkowych(extra_dir):
    """Tożsamość katalogu plików dodatkowych (do wejść etapu 11): nazwa + sha256 każdego .apxcch/.apxalt i SHA256.txt."""
    if not extra_dir or not os.path.isdir(extra_dir):
        return None
    w = {}
    for fn in sorted(os.listdir(extra_dir)):
        fp = os.path.join(extra_dir, fn)
        if os.path.isfile(fp) and (fn == 'SHA256.txt' or fn.endswith('.apxcch') or fn.endswith('.apxalt')):
            w[fn] = sha_pliku(fp)
    return hashlib.sha256(json.dumps(w, sort_keys=True).encode()).hexdigest()


def _pliki_dodatkowe(extra_dir, g0):
    """Pliki shortcuts-*.apxcch / landmarks-*.apxalt do korzenia ZIP-a, dokładnie jak dawne --extra-dir:
    nazwa musi zawierać 16 znaków graph_generation_id, suma zgodna z SHA256.txt (gdy jest)."""
    ed = os.path.expanduser(extra_dir)
    if not os.path.isdir(ed):
        raise BladPakietu('extra_dir nie jest katalogiem: %s' % ed)
    sums_ = {}
    sp_ = os.path.join(ed, 'SHA256.txt')
    if os.path.exists(sp_):
        with open(sp_, encoding='utf-8') as f:
            for ln_ in f:
                t_ = ln_.split()
                if len(t_) >= 2:
                    sums_[os.path.basename(t_[-1].lstrip('*'))] = t_[0].lower()
    out = []
    for fn in sorted(os.listdir(ed)):
        fp = os.path.join(ed, fn)
        if fn == 'SHA256.txt' or not os.path.isfile(fp) or not (fn.endswith('.apxcch') or fn.endswith('.apxalt')):
            continue
        if not sciezka_bezpieczna(fn):
            raise BladPakietu('zła nazwa pliku dodatkowego: %r' % fn)
        if g0[:16] not in fn:
            raise BladPakietu('ODMOWA: plik dodatkowy %s nie pasuje do graph_generation_id %s' % (fn, g0[:16]))
        with open(fp, 'rb') as f:
            b = f.read()
        hx = hashlib.sha256(b).hexdigest()
        if fn in sums_ and sums_[fn] != hx:
            raise BladPakietu('ODMOWA: SHA %s niezgodny z SHA256.txt' % fn)
        out.append((fn, b, hx))
    return out


# ---------- etap 12: walidacja paczki końcowej ----------
def _wczytaj_digest_inventory(operator_dir):
    import importlib.util
    import sys
    p = os.path.join(operator_dir, 'graph', 'code', 'reference', 'graph2.py')
    if not os.path.isfile(p):
        raise FileNotFoundError('brak %s' % p)
    d = os.path.dirname(p)
    dodano = d not in sys.path
    if dodano:
        sys.path.insert(0, d)
    stary = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location('_mapgen_graph2', p)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = stary
        if dodano:
            sys.path.remove(d)
    return mod.digest_inventory


def waliduj(paczka_dir, operator_dir, approval_id=None, integration_only=None, log=None):
    """Kontrole dawnego VALIDATE-PACKAGE-RC.py na paczce końcowej (i ZIP-ie dowodów). Wynik: VALIDATION.json w paczka_dir
    i zwracany słownik; R['technical_validation'] == 'PASS' tylko gdy wszystkie kontrole PASS. Niczego w paczce nie zmienia."""
    log = log or (lambda t: None)
    pkg = os.path.join(paczka_dir, NAZWA_PACZKI)
    evz = os.path.join(paczka_dir, NAZWA_DOWODOW)
    R = {'package': NAZWA_PACZKI, 'evidence': NAZWA_DOWODOW, 'checks': {}, 'not_run': list(NIE_URUCHOMIONE)}

    def chk(name, ok, detail=''):
        R['checks'][name] = {'status': 'PASS' if ok else 'FAIL', 'detail': detail}
        log(('PASS ' if ok else 'FAIL ') + name + ' ' + (detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False))[:300])

    def proba(name, fn):
        try:
            fn()
        except Exception as e:
            chk(name, False, '%s: %s' % (type(e).__name__, e))

    t0 = time.time()
    if not os.path.isfile(pkg) or not os.path.isfile(evz):
        chk('package_present', False, 'brak %s albo %s' % (pkg, evz))
        return _zakoncz_walidacje(R, paczka_dir, t0)
    R['package_sha256'] = sha_pliku(pkg)
    R['evidence_sha256'] = sha_pliku(evz)
    Z = zipfile.ZipFile(pkg)
    E = zipfile.ZipFile(evz)
    try:
        names = set(Z.namelist())
        enames = set(E.namelist())
        S = {}

        def c_zip():
            bad = Z.testzip()
            bad_e = E.testzip()
            sciezki = [n for n in list(names) + list(enames) if not sciezka_bezpieczna(n)]
            chk('zip_crc_all_members', bad is None and bad_e is None and not sciezki and len(Z.namelist()) == len(names),
                'first bad: %s %s, złe ścieżki: %s' % (bad, bad_e, sciezki[:3]) if (bad or bad_e or sciezki) else '%d + %d members' % (len(names), len(enames)))
        proba('zip_crc_all_members', c_zip)
        chk('unsigned_final_layout', 'release.json' not in names and 'release.sig' not in names and not any(n.startswith('offline-map/') or n.startswith('evidence/') for n in names),
            'paczka bez release.json/release.sig, pliki mapy w katalogu głównym')

        def c_sumy():
            sums = E.read(LAB_SUMY_W_DOWODACH).decode('utf-8').splitlines()
            mism, miss, pokryte = [], [], set()
            for line in sums:
                h, _, n = line.partition('  ')
                if n.startswith('offline-map/'):
                    rel, arch = n[len('offline-map/'):], Z
                    pokryte.add(rel)
                    if rel in ('manifest.json', 'core/manifest.json'):
                        if rel not in names:
                            miss.append(rel)
                        continue
                    nz = names
                elif n.startswith('evidence/'):
                    rel, arch, nz = n[len('evidence/'):], E, enames
                    if rel == 'LAB-MANIFEST.json':
                        if rel not in nz:
                            miss.append(n)
                        continue
                else:
                    miss.append(n)
                    continue
                if rel not in nz:
                    miss.append(n)
                    continue
                with arch.open(rel) as f:
                    if sha_strumien(f) != h:
                        mism.append(n)
            extra = [n for n in names if n not in pokryte and not _dodatkowy(n)]
            chk('SHA256SUMS_vs_members', not mism and not miss and not extra and bool(sums),
                'entries=%d mismatch=%d missing=%d unexpected=%d %s' % (len(sums), len(mism), len(miss), len(extra), (mism + miss + extra)[:3]))
        proba('SHA256SUMS_vs_members', c_sumy)

        lm = json.loads(E.read('LAB-MANIFEST.json'))
        m = json.loads(Z.read('manifest.json'))
        gm = json.loads(Z.read('core/manifest.json'))
        S['m'] = m

        def c_flagi():
            zle = []
            for nazwa, d in (('LAB-MANIFEST', lm), ('manifest', m), ('core/manifest', gm)):
                oczek = {'lab_status': 'RELEASE_CANDIDATE', 'role': 'RELEASE_CANDIDATE', 'integration_authorized': True,
                         'production_activation_authorized': False, 'graph_contract': CONTRACT, 'unresolved_release_blockers': 0}
                if integration_only is not None:
                    oczek['publication_authorized'] = not integration_only
                elif d.get('publication_authorized') not in (True, False):
                    zle.append('%s.publication_authorized=%r' % (nazwa, d.get('publication_authorized')))
                if approval_id is not None:
                    oczek['release_approval_id'] = approval_id
                for k, v in oczek.items():
                    if d.get(k) != v:
                        zle.append('%s.%s=%r' % (nazwa, k, d.get(k)))
            for k in ('not_for_navigation',):
                if m.get(k) is not False:
                    zle.append('manifest.%s=%r' % (k, m.get(k)))
            chk('release_flags_consistent', not zle, 'publication_authorized=%s integration_authorized=%s %s'
                % (m.get('publication_authorized'), m.get('integration_authorized'), zle[:4]))
        proba('release_flags_consistent', c_flagi)

        g = lm.get('national_gate_original', {}) or {}
        chk('gate_pass_zero_blockers', g.get('status') == 'PASS' and g.get('compiler_blockers') == 0 and g.get('source_missing_members') == 0,
            'status=%s blockers=%s missing=%s ignored=%s' % (g.get('status'), g.get('compiler_blockers'), g.get('source_missing_members'), g.get('source_missing_members_ignored')))
        chk('warnings_policy_recorded', bool(g.get('warning_policy')) and 'NATIONAL-WARNINGS.jsonl' in enames, 'accepted_warnings=%s' % g.get('accepted_warnings'))

        def c_pola():
            miss = [k for k in REQ if m.get(k) in (None, '', [], {}) and k not in REQ_MOGA_BYC_PUSTE]
            src_ = m.get('source') or {}
            miss += ['source.' + k for k in ('id', 'time_zone', 'tzdb_version', 'pbf_sha256') if not src_.get(k)]
            if src_.get('kind') != 'osm_pbf':
                miss.append('source.kind')
            chk('manifest_required_fields', not miss, miss or 'komplet (%d pól)' % len(REQ))
        proba('manifest_required_fields', c_pola)

        def c_graf():
            files = gm.get('graph_files')
            if files is None:
                chk('graph_files_match_inventory', False, 'no graph_files in core/manifest.json (keys: %s)' % list(gm)[:8])
                chk('graph_generation_id_recomputed', False, 'brak graph_files')
                return
            bad = []
            for it in files:
                n = None
                for kand in (it['path'], 'core/' + it['path']):
                    if kand in names:
                        n = kand
                        break
                if n is None:
                    cand = [x for x in names if x.endswith('/' + it['path'].split('/')[-1])]
                    n = cand[0] if len(cand) == 1 else None
                if n is None:
                    bad.append(('missing', it['path']))
                    continue
                with Z.open(n) as f:
                    s = sha_strumien(f)
                if s != it['sha256'] or Z.getinfo(n).file_size != it['bytes']:
                    bad.append(('differs', it['path']))
            chk('graph_files_match_inventory', not bad and bool(files), 'files=%d bad=%d %s' % (len(files), len(bad), bad[:3]))
            try:
                gid = _wczytaj_digest_inventory(operator_dir)(files)
                chk('graph_generation_id_recomputed', gid == gm.get('graph_generation_id') == m.get('graph_generation_id') == lm.get('graph_generation_id'), gid)
            except Exception as e:
                chk('graph_generation_id_recomputed', False, '%s: %s' % (type(e).__name__, e))
        proba('graph_files_match_inventory', c_graf)
        # Dawniej: edges == 15470122 na sztywno (jedna konkretna migawka OSM). Przy świeżych danych liczba się zmienia,
        # więc sprawdzamy zgodność LAB-MANIFEST z bramką kraju (ta sama migawka), nie stałą.
        chk('graph_counts_vs_gate', isinstance(lm.get('edges'), int) and lm.get('edges', 0) > 0 and lm.get('edges') == g.get('edges') and lm.get('groups') == g.get('groups'),
            'edges=%s groups=%s gate_edges=%s gate_groups=%s' % (lm.get('edges'), lm.get('groups'), g.get('edges'), g.get('groups')))
        chk('required_files_present', all(n in names for n in WYMAGANE_PLIKI), [n for n in WYMAGANE_PLIKI if n not in names])

        def c_sprite():
            spr = json.loads(Z.read('sprite.json'))
            ids_ok = all(k in spr for k in ('sign-b20', 'sign-a7', 'sign-g3', 'sign-d18', 'sign-ford', 'sign-signal'))
            chk('sprite_icons', ids_ok, sorted(spr))
            st = json.loads(Z.read('style-moto-day.json'))
            lid = {l_['id'] for l_ in st['layers']}
            chk('style_layer_ids_kept', {'parking', 'parking-p', 'signals'} <= lid and st.get('sprite') == '__SPRITE__',
                'sprite=%s ids_ok=%s' % (st.get('sprite'), {'parking', 'parking-p', 'signals'} <= lid))
            used = set()
            for l_ in st['layers']:
                v = (l_.get('layout') or {}).get('icon-image')
                if isinstance(v, str):
                    used.add(v)
            chk('style_icons_exist_in_sprite', all(i in spr for i in used if not i.startswith('[')), sorted(used))
        proba('sprite_icons', c_sprite)

        def c_poi():
            poi = json.loads(Z.read('poi.json'))
            cie = json.loads(Z.read('ciekawe.json'))
            chk('poi_and_places_nonempty', len(poi) > 0 and len(cie) > 0, 'poi=%d ciekawe=%d' % (len(poi), len(cie) if hasattr(cie, '__len__') else -1))
        proba('poi_and_places_nonempty', c_poi)

        def c_dodatkowe():
            g0 = m.get('graph_generation_id') or ''
            dod = sorted(n for n in names if _dodatkowy(n))
            zle = [n for n in dod if not g0 or g0[:16] not in n]
            chk('extra_files_match_graph', not zle, {'pliki': dod, 'niezgodne': zle})
        proba('extra_files_match_graph', c_dodatkowe)

        fs = files_sha256_zip(pkg)
        R['files_sha256'] = fs
        R['graph_generation_id'] = m.get('graph_generation_id')
        R['release_approval_id'] = m.get('release_approval_id')
        R['integration_only'] = not m.get('publication_authorized')
        sk = wczytaj_json(os.path.join(paczka_dir, RAPORT_SKLADANIA), {}) or {}
        chk('files_sha256_matches_assembly', sk.get('files_sha256') == fs, 'składanie=%s walidacja=%s' % (str(sk.get('files_sha256'))[:16], fs[:16]))
    except Exception as e:
        chk('package_readable', False, '%s: %s' % (type(e).__name__, e))
    finally:
        Z.close()
        E.close()
    return _zakoncz_walidacje(R, paczka_dir, t0)


def _dodatkowy(n):
    return '/' not in n and (n.endswith('.apxcch') or n.endswith('.apxalt'))


def _zakoncz_walidacje(R, paczka_dir, t0):
    R['elapsed_s'] = round(time.time() - t0)
    fails = [k for k, v in R['checks'].items() if v['status'] != 'PASS']
    R['technical_validation'] = 'PASS' if (R['checks'] and not fails) else 'FAIL'
    R['release_candidate_blockers'] = fails + ['NATIVE_READ_NOT_RUN (T797)', 'PIN_NOT_SET']
    R['verdict'] = ('TECHNICAL_VALIDATION_PASS; RELEASE_CANDIDATE only after native read on T797 and APK pin'
                    if R['technical_validation'] == 'PASS' else 'TECHNICAL_VALIDATION_FAIL')
    zapisz_json(os.path.join(paczka_dir, RAPORT_WALIDACJI), R)
    return R


# ---------- podpis ----------
def oznacz_zrodla(poi_snapshot=None, build_inputs=None):
    """Daty źródeł do release.json 'sources' (jak dotąd: z poi-snapshot.json; zapasowo build-inputs.json)."""
    osm = ov = None
    src = (poi_snapshot or {}).get('sources') or {}
    o = ((src.get('osm') or {}).get('release') or '')
    o = o.split('-', 1)[1][:10] if o.startswith('geofabrik-') else o[:10]
    osm = o or None
    ov = (src.get('overture') or {}).get('release') or None
    bi = build_inputs or {}
    if not osm:
        o = bi.get('osm_release') or ''
        o = o.split('-', 1)[1][:10] if o.startswith('geofabrik-') else o[:10]
        osm = o or bi.get('snapshot_date') or None
    if not ov:
        ov = bi.get('overture_release') or None
    return {k: v for k, v in (('osm', osm), ('overture', ov)) if v}


def release_statement(graph_generation_id, approval_id, integration_only, files_sha256, zrodla=None):
    """release.json: te same pola i ta sama serializacja co dotychczasowy MAKE-RELEASE.py (kontrakt Apex 1.0.3)."""
    rj = {'schema': 'apex-map-release-statement/1', 'graph_contract': CONTRACT, 'role': 'RELEASE_CANDIDATE', 'graph_generation_id': graph_generation_id,
          'release_approval_id': approval_id, 'integration_only': bool(integration_only), 'files_sha256': files_sha256}
    zr = {k: v for k, v in (('osm', (zrodla or {}).get('osm')), ('overture', (zrodla or {}).get('overture'))) if v}
    if zr:
        rj['sources'] = zr
    return rj, json.dumps(rj, ensure_ascii=False, indent=1, sort_keys=True).encode()


def _openssl(cmd, **kw):
    return subprocess.run(['openssl'] + cmd, capture_output=True, **kw)


def weryfikuj_podpis(pub, dane_json, dane_sig):
    with tempfile.TemporaryDirectory(prefix='mapgen-weryf-') as t:
        pj, ps = os.path.join(t, 'release.json'), os.path.join(t, 'release.sig')
        with open(pj, 'wb') as f:
            f.write(dane_json)
        with open(ps, 'wb') as f:
            f.write(dane_sig)
        r = _openssl(['dgst', '-sha256', '-verify', pub, '-signature', ps, pj])
        return r.returncode == 0


def podpisz(paczka_dir, key, files_sha256_oczekiwany, approval_id, integration_only, zrodla=None, haslo=None, archive_sha256_oczekiwany=None, log=None):
    """Podpisuje paczkę z paczka_dir. haslo: tekst (pierwsza linia stdin) albo None = pytanie openssl w terminalu.
    Zwraca release-report. BladPakietu(kod=5) przy złym haśle, kod=2 przy każdej innej odmowie; wtedy paczka bez zmian."""
    log = log or (lambda t: None)
    pkg = os.path.join(paczka_dir, NAZWA_PACZKI)
    key = os.path.expanduser(key or '')
    pub = klucz_publiczny(key)
    if not os.path.isfile(pkg):
        raise BladPakietu('brak paczki: %s' % pkg)
    if not key or not os.path.isfile(key) or not os.path.isfile(pub):
        raise BladPakietu('brak klucza wydawcy (%s) albo klucza publicznego (%s); najpierw: python3 pakiet.py genkey' % (key, pub))
    if _ma_podpis(pkg):
        raise BladPakietu('paczka jest już podpisana (release.json w ZIP-ie); nie podpisuję drugi raz')
    if archive_sha256_oczekiwany and sha_pliku(pkg) != archive_sha256_oczekiwany:
        raise BladPakietu('ODMOWA: suma ZIP-a paczki inna niż w biezaca.json (paczka zmieniona po walidacji)')
    fs = files_sha256_zip(pkg)
    if fs != files_sha256_oczekiwany:
        raise BladPakietu('ODMOWA: files_sha256 paczki (%s) inny niż w biezaca.json (%s): paczka zmieniona po walidacji' % (fs[:16], str(files_sha256_oczekiwany)[:16]))
    with zipfile.ZipFile(pkg) as z:
        m = json.loads(z.read('manifest.json'))
        gm = json.loads(z.read('core/manifest.json'))
        liczba = len([i for i in z.infolist() if not i.filename.endswith('/')])
    gid = m.get('graph_generation_id')
    if not gid or gid != gm.get('graph_generation_id'):
        raise BladPakietu('ODMOWA: graph_generation_id niezgodny w manifestach')
    if m.get('release_approval_id') != approval_id:
        raise BladPakietu('ODMOWA: approval_id w params.json (%s) inny niż w paczce (%s): zbuduj paczkę ponownie' % (approval_id, m.get('release_approval_id')))
    if bool(m.get('publication_authorized')) != (not integration_only):
        raise BladPakietu('ODMOWA: integration_only w params.json inne niż w paczce: zbuduj paczkę ponownie')
    rj, rb = release_statement(gid, approval_id, integration_only, fs, zrodla)
    tmpd = tempfile.mkdtemp(prefix='.podpis-', dir=paczka_dir)
    try:
        rp = os.path.join(tmpd, 'release.json')
        sp = os.path.join(tmpd, 'release.sig')
        with open(rp, 'wb') as f:
            f.write(rb)
        log('podpisuję release.json (hasło klucza: %s)' % ('stdin' if haslo is not None else 'pytanie openssl'))
        if haslo is not None:
            r = _openssl(['dgst', '-sha256', '-sign', key, '-passin', 'stdin', '-out', sp, rp], input=(haslo.rstrip('\n') + '\n').encode())
            err = r.stderr.decode('utf-8', 'replace')
        else:
            # pytanie openssl w terminalu: stderr nie jest przechwytywany (tam może być pytanie o hasło)
            r = subprocess.run(['openssl', 'dgst', '-sha256', '-sign', key, '-out', sp, rp])
            err = 'bad decrypt (tryb pytania w terminalu)' if r.returncode else ''
        if r.returncode or not os.path.isfile(sp) or os.path.getsize(sp) == 0:
            # OpenSSL 3 (Homebrew): „Could not read private key … bad decrypt”; LibreSSL (/usr/bin/openssl w macOS): „unable to load
            # key file … bad decrypt” albo „bad password read”. Klucz jako plik istnieje (sprawdzone wyżej), więc to hasło.
            if re.search(r'bad decrypt|bad password|wrong password|unable to load|could not (read|find|load)[a-z ]* key|error reading|decrypt',
                         err, re.I):
                raise BladPakietu('BŁĄD podpisu: złe hasło klucza wydawcy', kod=5)
            raise BladPakietu('BŁĄD podpisu (openssl kod %d)' % r.returncode)
        with open(sp, 'rb') as f:
            sig = f.read()
        if not weryfikuj_podpis(pub, rb, sig):
            raise BladPakietu('podpis nie przechodzi weryfikacji kluczem publicznym %s (klucz prywatny i publiczny nie pasują?)' % pub)
        _dopisz_do_zip(pkg, [('release.json', rb), ('release.sig', sig)], rb, sig, fs, pub)
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)
    rep = {'archive': NAZWA_PACZKI, 'archive_sha256': sha_pliku(pkg), 'files_sha256': fs, 'graph_generation_id': gid,
           'release_approval_id': approval_id, 'integration_only': bool(integration_only), 'files': liczba, 'signature_verified': True}
    zapisz_atomowo(pkg + '.sha256', ('%s  %s\n' % (rep['archive_sha256'], rep['archive'])).encode())
    zapisz_atomowo(os.path.join(paczka_dir, RAPORT_PODPISU), json.dumps(rep, indent=1).encode())
    log('paczka podpisana i zweryfikowana: %s' % pkg)
    return rep


def _dopisz_do_zip(pkg, pliki, rb, sig, fs, pub):
    """Dopisuje release.json i release.sig na końcu ZIP-a; po zapisie kontrola. Przy błędzie przywraca ZIP do stanu sprzed podpisu."""
    with zipfile.ZipFile(pkg) as z:
        start_dir = z.start_dir
    with open(pkg, 'rb') as f:
        f.seek(start_dir)
        ogon = f.read()
    try:
        with zipfile.ZipFile(pkg, 'a', zipfile.ZIP_STORED, allowZip64=True) as zo:
            for n, b in pliki:
                zo.writestr(n, b)
        with zipfile.ZipFile(pkg) as zc:
            if zc.read('release.json') != rb or zc.read('release.sig') != sig:
                raise BladPakietu('release.json/release.sig w ZIP-ie różni się od podpisanego')
        if files_sha256_zip(pkg) != fs:
            raise BladPakietu('files_sha256 po dopisaniu podpisu niezgodny')
        with zipfile.ZipFile(pkg) as zc:
            if not weryfikuj_podpis(pub, zc.read('release.json'), zc.read('release.sig')):
                raise BladPakietu('podpis w ZIP-ie nie przechodzi weryfikacji')
    except BaseException:
        with open(pkg, 'r+b') as f:
            f.truncate(start_dir)
            f.seek(start_dir)
            f.write(ogon)
        raise


def sprawdz_podpisana(paczka_dir, key):
    """Dla publish-check: None gdy paczka podpisana i zgodna, inaczej powód (po polsku)."""
    rel = wczytaj_json(os.path.join(paczka_dir, RAPORT_PODPISU))
    if not rel:
        return 'brak release-report.json (paczka nie jest podpisana)'
    z = os.path.join(paczka_dir, rel.get('archive') or NAZWA_PACZKI)
    try:
        with zipfile.ZipFile(z) as zf:
            rj_b = zf.read('release.json')
            sig = zf.read('release.sig')
        rj = json.loads(rj_b)
        if files_sha256_zip(z) != rj.get('files_sha256'):
            return 'files_sha256 w paczce niezgodny'
        if sha_pliku(z) != rel.get('archive_sha256'):
            return 'archive_sha256 niezgodny z raportem'
        if not weryfikuj_podpis(klucz_publiczny(os.path.expanduser(key)), rj_b, sig):
            return 'podpis niepoprawny'
    except Exception as e:
        return 'paczki nie da się sprawdzić: %s: %s' % (type(e).__name__, e)
    return None


# ---------- klucz wydawcy (jednorazowo, w terminalu) ----------
def genkey(key):
    key = os.path.expanduser(key)
    if os.path.exists(key):
        raise BladPakietu('Klucz już istnieje: %s (nie nadpisuję)' % key)
    d = os.path.dirname(key)
    os.makedirs(d, mode=0o700, exist_ok=True)
    tmp = key + '.plain'
    try:
        if subprocess.call(['openssl', 'ecparam', '-name', 'prime256v1', '-genkey', '-noout', '-out', tmp]):
            raise BladPakietu('openssl ecparam nie powiódł się')
        print('Podaj hasło klucza (dwa razy; nie wpisuj go w czacie):')
        if subprocess.call(['openssl', 'ec', '-in', tmp, '-aes256', '-out', key]):
            raise BladPakietu('openssl ec nie powiódł się')
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    os.chmod(key, 0o600)
    pem = klucz_publiczny(key)
    print('Hasło, żeby wyliczyć klucz publiczny:')
    if subprocess.call(['openssl', 'ec', '-in', key, '-pubout', '-out', pem]):
        raise BladPakietu('nie udało się wyliczyć klucza publicznego')
    der = subprocess.run(['openssl', 'ec', '-pubin', '-in', pem, '-pubout', '-outform', 'DER'], capture_output=True, check=True).stdout
    print('Klucz publiczny (PEM) zapisany:', pem)
    with open(pem) as f:
        print(f.read())
    print('SPKI DER base64:', base64.b64encode(der).decode())
    print('SPKI SHA-256:', hashlib.sha256(der).hexdigest())


if __name__ == '__main__':
    import argparse
    import sys
    sys.dont_write_bytecode = True
    ap = argparse.ArgumentParser(description='Klucz wydawcy paczek mapy (jednorazowo).')
    s = ap.add_subparsers(dest='c', required=True)
    g_ = s.add_parser('genkey')
    g_.add_argument('--key', default='~/.apex-map-key/wydawca.pem')
    a_ = ap.parse_args()
    try:
        genkey(a_.key)
    except BladPakietu as e:
        sys.exit(str(e))
