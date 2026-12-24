"""Pomocnicze dla testów mapgen 2: syntetyczny pakiet LAB (jak z assemble.py), operator-atrapa, klucz testowy P-256."""
import hashlib
import json
import os
import subprocess
import zipfile

MAPGEN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTY = os.path.dirname(os.path.abspath(__file__))
DATA = (2026, 12, 10, 12, 0, 0)
GID_REGEX_SAFE = 'abc'

GRAPH2_PY = '''import hashlib
def sha(b): return hashlib.sha256(b).hexdigest()
def digest_inventory(rows):
    return sha(''.join(f'{r["path"]}\\0{r["sha256"]}\\n' for r in sorted(rows, key=lambda x: x['path'])).encode('utf-8'))
'''

# atrapa assemble.py: pakuje praca/offline-map + praca/evidence w ZIP LAB z SHA256SUMS (jak koniec prawdziwego assemble.py)
ASSEMBLE_PY = r'''import hashlib, os, sys, zipfile
w = sys.argv[1]
def sha(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        h.update(f.read())
    return h.hexdigest()
if os.environ.get('ATRAPA_ASSEMBLE_BLAD'):
    sys.exit('atrapa assemble: celowy blad')
files = []
for base in ('offline-map', 'evidence'):
    for root, dirs, fs in os.walk(os.path.join(w, base)):
        dirs.sort()
        for fn in sorted(fs):
            files.append(os.path.relpath(os.path.join(root, fn), w).replace(os.sep, '/'))
files.sort()
man = {n: sha(os.path.join(w, n)) for n in files}
open(os.path.join(w, 'SHA256SUMS'), 'w').write(''.join('%s  %s\n' % (h, n) for n, h in sorted(man.items())))
z = os.path.join(w, 'APEX-MAP-POLAND-GRAPH2-LAB-NOT_FOR_NAVIGATION.zip')
with zipfile.ZipFile(z, 'x', zipfile.ZIP_STORED, allowZip64=True) as zf:
    for n in files + ['SHA256SUMS']:
        zf.write(os.path.join(w, n), n)
print('LAB_BINARY_PACKAGE_COMPLETE', z)
'''


def sha(b):
    return hashlib.sha256(b).hexdigest()


def digest_inventory(rows):
    return sha(''.join(f'{r["path"]}\0{r["sha256"]}\n' for r in sorted(rows, key=lambda x: x['path'])).encode('utf-8'))


def jb(o):
    return json.dumps(o, ensure_ascii=False, indent=2, sort_keys=True).encode() + b'\n'


def pliki_lab(sprite_pelny=True, poi=None):
    """Słownik ścieżka -> bajty: minimalny pakiet LAB, który spełnia wymagania dawnego MAKE-RELEASE.py i VALIDATE-PACKAGE-RC."""
    g1 = b'NTG2' + bytes(range(64))
    g2 = b'NTG2' + bytes(range(64, 160))
    gf = [{'path': 'core/g_2.ntg2', 'sha256': sha(g2), 'bytes': len(g2)}, {'path': 'core/g_1.ntg2', 'sha256': sha(g1), 'bytes': len(g1)}]
    gid = digest_inventory(gf)
    source = {'kind': 'osm_pbf', 'id': 'poland-2026-12-07', 'time_zone': 'Europe/Warsaw', 'tzdb_version': '2026a', 'pbf_sha256': 'ab' * 32,
              'overture_sha256': 'cd' * 32, 'scope': 'POLAND_COUNTRY_LAB'}
    flags = {'lab_status': 'LAB_UNVALIDATED', 'not_for_navigation': True, 'production_gate': 'NO_GO', 'publication_authorized': False,
             'integration_authorized': False, 'production_activation_authorized': False, 'native_runtime': 'NOT_RUN', 'unresolved_release_blockers': 0}
    gate = {'status': 'PASS', 'compiler_blockers': 0, 'source_missing_members': 0, 'source_missing_members_ignored': 0, 'warning_policy': 'accept-listed',
            'accepted_warnings': 3, 'edges': 1234, 'groups': 56}
    core = dict(flags, files=[['a_index.nta', 4, 0]], graph_contract='apex-map-d1-graph/2.0', graph_generation_id=gid, graph_files=gf,
                required_capabilities=['graph2'], condition_coverage_utc=[0, 1], source=source)
    m = dict(flags, graph_contract='apex-map-d1-graph/2.0', graph_generation_id=gid, graph_files=gf, required_capabilities=['graph2'],
             condition_coverage_utc=[0, 1], source=source, role='LAB_CANDIDATE', core='core', tiles='map.pmtiles', style='style.json',
             region='APEX POLAND GRAPH2 LAB — NOT FOR NAVIGATION', poi_generation_id='poi-gen-1', bbox_wsen=[14.0, 49.0, 24.1, 55.2],
             build_provenance={'osm_sha256': 'ab' * 32})
    sprite = {k: {'x': 0, 'y': 0, 'width': 8, 'height': 8, 'pixelRatio': 1} for k in
              ('sign-b20', 'sign-a7', 'sign-g3', 'sign-d18', 'sign-ford', 'sign-signal', 'parking')}
    if not sprite_pelny:
        sprite.pop('sign-ford')
    styl = {'version': 8, 'sprite': '__SPRITE__', 'layers': [
        {'id': 'parking', 'type': 'symbol', 'source-layer': 'poi', 'layout': {'icon-image': 'parking'}},
        {'id': 'parking-p', 'type': 'symbol', 'source-layer': 'poi'},
        {'id': 'signals', 'type': 'symbol', 'source-layer': 'roads', 'layout': {'icon-image': 'sign-signal'}},
        {'id': 'prg', 'type': 'line', 'source-layer': 'prg'}]}
    sb = jb(styl)
    snap = {'poi_generation_id': 'poi-gen-1', 'records': [], 'sources': {'osm': {'release': 'geofabrik-2026-12-07T21:21:35+00:00', 'pbf_sha256': 'ab' * 32},
                                                                     'overture': {'release': '2026-11-18.0'}}}
    lm = dict(flags, scope='POLAND_COUNTRY_LAB', graph_generation_id=gid, nodes=10, edges=1234, groups=56, source=source,
              poi_generation_id='poi-gen-1', national_gate_original=gate)
    return {
        'offline-map/map.pmtiles': b'PMTiles' + bytes(500),
        'offline-map/style.json': sb, 'offline-map/style-moto-day.json': sb, 'offline-map/style-moto-night.json': sb,
        'offline-map/style-car-day.json': sb, 'offline-map/style-car-night.json': sb,
        'offline-map/sprite.json': jb(sprite), 'offline-map/sprite.png': b'\x89PNG1', 'offline-map/sprite@2x.json': jb(sprite),
        'offline-map/sprite@2x.png': b'\x89PNG2',
        'offline-map/poi.json': jb(poi if poi is not None else [{'name': 'Orlen', 'k': 1}]),
        'offline-map/ciekawe.json': jb([{'n': 'Zamek', 'g': [50.0, 20.0]}]),
        'offline-map/admin-index.json': jb({'a': 1}),
        'offline-map/core/a_index.nta': b'NTA1',
        'offline-map/core/g_1.ntg2': g1, 'offline-map/core/g_2.ntg2': g2,
        'offline-map/core/manifest.json': jb(core),
        'offline-map/manifest.json': jb(m),
        'evidence/LAB-MANIFEST.json': jb(lm),
        'evidence/NATIONAL-WARNINGS.jsonl': b'{"status":"WARN_X"}\n',
        'evidence/poi-snapshot.json': jb(snap),
        'evidence/cartography-code.sha256': b'ef' * 32 + b'\n',
    }


def zrob_lab_zip(out, pliki=None, dodatkowe=None):
    """ZIP LAB jak z assemble.py: pliki posortowane, SHA256SUMS na końcu, stała data."""
    pliki = dict(pliki or pliki_lab())
    sums = ''.join('%s  %s\n' % (sha(b), n) for n, b in sorted(pliki.items()))
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_STORED) as z:
        for n in sorted(pliki):
            z.writestr(zipfile.ZipInfo(n, DATA), pliki[n])
        for n, b in (dodatkowe or {}).items():
            z.writestr(zipfile.ZipInfo(n, DATA), b)
        z.writestr(zipfile.ZipInfo('SHA256SUMS', DATA), sums.encode())
    return out


def zapisz_drzewo(root, pliki):
    for n, b in pliki.items():
        p = os.path.join(root, n)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'wb') as f:
            f.write(b)


def operator_atrapa(root):
    os.makedirs(os.path.join(root, 'graph', 'code', 'reference'), exist_ok=True)
    with open(os.path.join(root, 'graph', 'code', 'reference', 'graph2.py'), 'w') as f:
        f.write(GRAPH2_PY)
    with open(os.path.join(root, 'assemble.py'), 'w') as f:
        f.write(ASSEMBLE_PY)
    return root


def klucz_testowy(katalog, haslo):
    """Jednorazowy klucz ECDSA P-256 zaszyfrowany hasłem testowym (hasło przez stdin openssl). Zwraca ścieżkę .pem."""
    os.makedirs(katalog, exist_ok=True)
    plain = os.path.join(katalog, 'plain.pem')
    key = os.path.join(katalog, 'wydawca.pem')
    subprocess.run(['openssl', 'ecparam', '-name', 'prime256v1', '-genkey', '-noout', '-out', plain], check=True, capture_output=True)
    subprocess.run(['openssl', 'ec', '-in', plain, '-aes256', '-passout', 'stdin', '-out', key], input=(haslo + '\n').encode(), check=True, capture_output=True)
    subprocess.run(['openssl', 'ec', '-in', key, '-passin', 'stdin', '-pubout', '-out', key[:-4] + '.pub.pem'], input=(haslo + '\n').encode(),
                   check=True, capture_output=True)
    os.remove(plain)
    return key
