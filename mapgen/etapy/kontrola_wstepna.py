"""Etap 1: kontrola wstępna (KONTRAKT.md p. 4): narzędzia i wersje, wolne miejsce, zasoby, params, suma kodu operatora.

Przy pierwszym uruchomieniu zasila BASE/zasoby z istniejących katalogów (dawne ~/apex-ir-mac/op-r42/prg i ~/apex-map-mac/ws/
{glyphs,dem,wiki-cache.json,wikidata-cache.json}). Każdy zasób ma obok plik <nazwa>.sha256 z sumą treści.
Wymagane: prg, glyphs. Opcjonalne (etapy umieją je odtworzyć): dem, wiki.
Narzędzia w PATH: osmium, tippecanoe, openssl. SDK overturemaps to pakiet Pythona (nie polecenie): sprawdzany jak w etapie „overture”."""
import hashlib
import importlib
import json
import os
import re
import shutil
import subprocess
import sys

import pakiet
from silnik import BladEtapu, sha256_katalogu

NAZWA = 'Kontrola wstępna'
OCZEKIWANE_S = 60

# (narzędzie w PATH, argumenty do wypisania wersji, jak je zdobyć). SDK overturemaps NIE jest narzędziem w PATH: to pakiet
# Pythona, sprawdzany niżej tą samą funkcją co etap „overture” (znajdz_python).
NARZEDZIA = (('osmium', ['--version'], 'Homebrew: brew install osmium-tool'),
             ('tippecanoe', ['--version'], 'Homebrew: brew install tippecanoe'),
             ('openssl', ['version'], 'jest w macOS jako /usr/bin/openssl; sprawdź PATH procesu agenta'))
WOLNE_GB = 80
# pliki operatora, bez których assemble.py i walidacja nie ruszą
OPERATOR_WYMAGANE = ('assemble.py', 'graph/code/reference/graph2.py', 'graph/PINS.json', 'legacy/beta_acceptance.py',
                     'prg/PRG-PROVENANCE.json', 'prg/admin-index.json')
ZASOBY_WYMAGANE = ('prg', 'glyphs')


def _zrodla_zasobow(params):
    """Skąd zasilić zasoby przy pierwszym uruchomieniu. Dawne klucze params.json ('ws', 'operator') są brane pod uwagę;
    'zasoby_zrodla' (słownik nazwa -> ścieżka) nadpisuje wszystko."""
    ws = os.path.expanduser(params.get('ws') or '~/apex-map-mac/ws')
    op = os.path.expanduser(params.get('operator') or '~/apex-ir-mac/op-r42')
    z = {'prg': os.path.join(op, 'prg'), 'glyphs': os.path.join(ws, 'glyphs'), 'dem': os.path.join(ws, 'dem'),
         'wiki/wiki-cache.json': os.path.join(ws, 'wiki-cache.json'), 'wiki/wikidata-cache.json': os.path.join(ws, 'wikidata-cache.json')}
    for k, v in (params.get('zasoby_zrodla') or {}).items():
        z[k] = os.path.expanduser(v)
    return z


def _suma(p):
    return sha256_katalogu(p) if os.path.isdir(p) else pakiet.sha_pliku(p)


def _kopiuj(src, dst, ctx):
    """Kopia atomowa (do nazwy tymczasowej, potem rename). Na macOS klon APFS (cp -c), gdy się da."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + '.tmp-kopia'
    if os.path.lexists(tmp):
        shutil.rmtree(tmp) if os.path.isdir(tmp) and not os.path.islink(tmp) else os.remove(tmp)
    ok = False
    if sys.platform == 'darwin':
        ok = subprocess.call(['cp', '-Rc', src, tmp], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0
    if not ok:
        if os.path.isdir(src):
            shutil.copytree(src, tmp, symlinks=True)
        else:
            shutil.copy2(src, tmp)
    os.replace(tmp, dst)
    ctx.log('zasób skopiowany: %s -> %s' % (src, dst))


def _wersja(nazwa, arg):
    try:
        r = subprocess.run([nazwa] + arg, capture_output=True, timeout=60)
        t = (r.stdout or r.stderr).decode('utf-8', 'replace').strip().splitlines()
        return t[0][:120] if t else '(brak opisu wersji)'
    except Exception as e:
        return '(nie odpowiada: %s)' % type(e).__name__


def wejscia(ctx):
    P = ctx.params
    sumy_op = os.path.join(ctx.operator, 'SHA256SUMS')
    return {
        'approval_id': P.get('approval_id'),
        'integration_only': P.get('integration_only'),
        'key': P.get('key'),
        'operator_SHA256SUMS': pakiet.sha_pliku(sumy_op) if os.path.isfile(sumy_op) else None,
        'python': sys.version.split()[0],
        'zasoby': sorted(os.listdir(ctx.zasoby)) if os.path.isdir(ctx.zasoby) else [],
    }


def wykonaj(ctx):
    P = ctx.params
    bledy = []
    uwagi = []
    # params
    ap = P.get('approval_id')
    if not ap:
        bledy.append('brak approval_id w %s (zgoda Adriana, np. ADRIAN-20261215-...-01)' % os.path.join(ctx.base, 'mapgen', 'params.json'))
    elif not isinstance(ap, str) or not re.fullmatch(pakiet.ZGODA_RE, ap):
        bledy.append('approval_id w params.json: dozwolone [A-Za-z0-9._:-], 1-128 znaków')
    if not isinstance(P.get('integration_only', True), bool):
        bledy.append('integration_only w params.json musi być true albo false')
    key = P.get('key') or ''
    if not os.path.isfile(key) or not os.path.isfile(pakiet.klucz_publiczny(key)):
        uwagi.append('brak klucza wydawcy %s (albo .pub.pem obok): budowa przejdzie, podpis nie' % key)
    if P.get('extra_dir') and not os.path.isdir(P['extra_dir']):
        bledy.append('extra_dir z params.json nie istnieje: %s' % P['extra_dir'])
    elif P.get('extra_dir'):
        dod = [n for n in sorted(os.listdir(P['extra_dir'])) if n.endswith(('.apxcch', '.apxalt'))]
        if dod:
            # pliki dodatkowe są przypisane do jednego graph_generation_id; świeże dane OSM = nowy graf = odmowa w etapie 11
            uwagi.append('extra_dir (%s) zawiera %d plików dodatkowych (np. %s) policzonych dla konkretnego grafu: przy świeżych danych OSM '
                         'graf będzie inny i etap „Składanie paczki” odmówi. Dla budowy od zera usuń extra_dir z params.json.'
                         % (P['extra_dir'], len(dod), dod[0]))
    alt = os.path.expanduser(P.get('narzedzie_alt') or os.path.join(ctx.base, 'narzedzia', 'nt-altbuild'))
    if not os.path.isfile(alt):
        uwagi.append('brak %s: mapa powstanie, ale bez pliku przyspieszającego, więc trasy offline będą liczyć się dłużej' % alt)
    # narzędzia
    wersje = {'python3': sys.version.split()[0]}
    for n, arg, skad in NARZEDZIA:
        if not shutil.which(n):
            bledy.append('brak narzędzia %s (%s)' % (n, skad))
            continue
        wersje[n] = _wersja(n, arg)
    # SDK Overture (pakiet Pythona, potrzebny w etapie 3): sprawdzany już tu, żeby brak wyszedł w pierwszej minucie
    try:
        ov = importlib.import_module((__package__ or 'etapy') + '.overture')
        wersje['overturemaps (python)'] = ov.znajdz_python(ctx)
    except Exception as e:
        bledy.append(str(e))
    ctx.szczegol('narzędzia: ' + ', '.join('%s %s' % (k, v.split()[-1] if v else '') for k, v in wersje.items() if not k.startswith('overturemaps')))
    # wolne miejsce
    os.makedirs(ctx.base, exist_ok=True)
    wolne = shutil.disk_usage(ctx.base).free
    prog = float(P.get('min_wolne_gb', WOLNE_GB))
    if wolne < prog * 1e9:
        bledy.append('za mało miejsca na dysku: %.0f GB wolne, potrzeba ≥ %.0f GB (usuń stare budowy z %s)' % (wolne / 1e9, prog, os.path.join(ctx.base, 'budowy')))
    # operator
    op_sum = None
    if not os.path.isdir(ctx.operator):
        bledy.append('brak kodu operatora %s (kod mapgen niekompletny)' % ctx.operator)
    else:
        brak = [f for f in OPERATOR_WYMAGANE if not os.path.isfile(os.path.join(ctx.operator, f))]
        if brak:
            bledy.append('w kodzie operatora brak: %s' % ', '.join(brak))
        sp = os.path.join(ctx.operator, 'SHA256SUMS')
        if os.path.isfile(sp):
            zle, nieobecne = [], []
            with open(sp, encoding='utf-8') as f:
                for ln in f:
                    h, _, n = ln.rstrip('\n').partition('  ')
                    if not n:
                        continue
                    fp = os.path.join(ctx.operator, n)
                    if not os.path.isfile(fp):
                        nieobecne.append(n)
                    elif pakiet.sha_pliku(fp) != h:
                        zle.append(n)
            if zle:
                bledy.append('operator niezgodny z SHA256SUMS: %s' % ', '.join(zle[:5]))
            if nieobecne:
                uwagi.append('operator: %d plików z SHA256SUMS nie ma w kodzie (np. %s)' % (len(nieobecne), ', '.join(nieobecne[:3])))
        else:
            uwagi.append('operator bez SHA256SUMS: zapisuję tylko sumę katalogu')
        op_sum = sha256_katalogu(ctx.operator)
    # zasoby
    zasoby = {}
    zr = _zrodla_zasobow(P)
    for nazwa, src in zr.items():
        dst = os.path.join(ctx.zasoby, nazwa)
        sumf = dst + '.sha256'
        if not os.path.exists(dst):
            if os.path.exists(src):
                ctx.szczegol('zasilam zasoby: %s' % nazwa)
                _kopiuj(src, dst, ctx)
            else:
                if nazwa in ZASOBY_WYMAGANE:
                    bledy.append('brak zasobu %s: nie ma ani %s, ani %s' % (nazwa, dst, src))
                else:
                    uwagi.append('brak zasobu %s (opcjonalny; etap go odtworzy)' % nazwa)
                continue
        s = _suma(dst)
        stara = None
        if os.path.isfile(sumf):
            with open(sumf, encoding='utf-8') as f:
                stara = (f.read().split() or [None])[0]
        if stara and stara != s:
            uwagi.append('zasób %s zmienił się od ostatniej sumy (zapisuję nową)' % nazwa)
        if stara != s:
            pakiet.zapisz_atomowo(sumf, ('%s  %s\n' % (s, os.path.basename(dst))).encode())
        zasoby[nazwa] = s
    for u in uwagi:
        ctx.log('UWAGA: ' + u)
    if bledy:
        # jeden wiersz (stan.json), ale każdy problem osobno i ponumerowany, żeby dało się je przeczytać w Stacji
        if len(bledy) == 1:
            raise BladEtapu(bledy[0])
        raise BladEtapu('%d problemy do usunięcia przed budową: ' % len(bledy) + '; '.join('(%d) %s' % (i, b) for i, b in enumerate(bledy, 1)))
    return {'szczegol': 'narzędzia OK, %.0f GB wolne, zasoby: %s' % (wolne / 1e9, ', '.join(sorted(zasoby)) or 'brak'),
            'narzedzia': wersje, 'wolne_gb': round(wolne / 1e9, 1), 'zasoby': zasoby, 'operator_sha256': op_sum, 'uwagi': uwagi,
            'params_sha256': hashlib.sha256(json.dumps({k: P.get(k) for k in ('approval_id', 'integration_only', 'osm_url', 'overture_release')},
                                                       sort_keys=True).encode()).hexdigest()}
