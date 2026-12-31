"""Silnik etapów mapgen 2 (KONTRAKT.md p. 1–5). Python 3.9+, tylko biblioteka standardowa.

- jedna budowa naraz: flock na BASE/.budowa.lock (druga = kod 4, „budowa już trwa”);
- katalog budowy BASE/budowy/<ID>/: budowa.json, dziennik.log (jedyny dziennik), wejscia/, praca/, etapy/<klucz>.json, paczka/;
- etap pomijany WYŁĄCZNIE gdy etapy/<klucz>.json ma stan "zrobiony" i jego wejscia_sha256 równa się sumie policzonej teraz
  (tożsamość wejść z modułu etapu + suma kodu źródłowego modułu etapu);
- BASE/stan.json: zapis atomowy przy każdej zmianie i co ≤ 30 s (wątek);
- STOP: plik STOP w katalogu budowy + SIGTERM do grupy procesów etapu; budowa kończy się stanem „zatrzymana” (kod 3).
Moduły etapów ładowane leniwie po kluczu (importlib), z pakietu `etapy` albo innego wskazanego (testy)."""
import collections
import datetime
import errno
import fcntl
import hashlib
import importlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback

sys.dont_write_bytecode = True  # kod nie pisze do własnego katalogu (__pycache__)

import pakiet  # noqa: E402
from etapy import KLUCZE, NAZWY, OCZEKIWANE  # noqa: E402

KOD_DIR = os.path.dirname(os.path.abspath(__file__))
WERSJA_KONTRAKTU = 2
FORMAT_GRAFU = 'apex-map-d1-graph/2.0'
CO_ILE_S = 10           # stan.json co najwyżej co tyle sekund bez zmian (kontrakt: ≤ 30 s)
OGON_ETAPU = 30
OGON_DZIENNIKA = 50
MAKS_WIERSZ = 600       # znaków wiersza dziennika w stan.json (Stacja czyta status agenta do 256 KB; pełny wiersz zostaje w dzienniku)
KATALOGI_NARZEDZI = ('/opt/homebrew/bin', '/usr/local/bin')   # Homebrew (Apple Silicon, Intel): launchd daje procesom tylko /usr/bin:/bin:…
DOMYSLNE_PARAMS = {
    'approval_id': None,
    'integration_only': True,
    'key': '~/.apex-map-key/wydawca.pem',
    'overture_release': None,
    'osm_url': 'https://download.geofabrik.de/europe/poland-latest.osm.pbf',
    'zachowaj_budowy': 2,
    'extra_dir': None,
    'narzedzie_alt': None,
}

KOD_OK, KOD_BLAD, KOD_ZATRZYMANA, KOD_ZAJETE, KOD_HASLO = 0, 2, 3, 4, 5
ID_BUDOWY_RE = re.compile(r'[0-9]{8}-[0-9]{6}')
DECYZJA_TYLKO_TABLET = 'podpisana, gotowa do wysłania na tablet; nie jest przeznaczona do publikacji dla kolegów'


class BladEtapu(Exception):
    """Błąd etapu: komunikat po polsku, co się stało i co zrobić."""


class Zatrzymano(BaseException):
    """Budowę zatrzymano poleceniem stop (plik STOP / SIGTERM). BaseException: `except Exception` w kodzie etapu jej nie połknie."""


class Zajete(Exception):
    """Inna budowa trzyma blokadę."""


# ---------- miejsca i pliki ----------
def base_dir():
    return os.path.abspath(os.path.expanduser(os.environ.get('MAPGEN_BASE') or '~/apex-map-mac'))


def teraz():
    return datetime.datetime.now(datetime.timezone.utc)


def iso(t=None):
    return (t or teraz()).strftime('%Y-%m-%dT%H:%M:%SZ')


def jl(p, d=None):
    return pakiet.wczytaj_json(p, d)


def jw(p, o):
    pakiet.zapisz_json(p, o)


def sha256_pliku(p):
    return pakiet.sha_pliku(p)


def sha256_katalogu(p):
    """Suma drzewa katalogu: ścieżki względne + sumy plików (posortowane). Dowiązania symboliczne: cel jako tekst."""
    h = hashlib.sha256()
    for root, dirs, files in os.walk(p):
        dirs.sort()
        for fn in sorted(files):
            fp = os.path.join(root, fn)
            rel = os.path.relpath(fp, p).replace(os.sep, '/')
            if os.path.islink(fp):
                h.update(('L %s %s\n' % (rel, os.readlink(fp))).encode('utf-8'))
            else:
                h.update(('F %s %s\n' % (rel, sha256_pliku(fp))).encode('utf-8'))
    return h.hexdigest()


def wczytaj_params(base):
    p = json.loads(json.dumps(DOMYSLNE_PARAMS))
    u = jl(os.path.join(base, 'mapgen', 'params.json'), {}) or {}
    if not isinstance(u, dict):
        u = {}
    p.update(u)
    for k in ('key', 'extra_dir'):
        if isinstance(p.get(k), str) and p[k]:
            p[k] = os.path.expanduser(p[k])
    return p


def kod_commit():
    """Agent rozpakowuje kod do BASE/kod/<commit>/mapgen/: commit = nazwa katalogu nad mapgen/ (to jest kod, który naprawdę działa).
    Gdy kod leży gdzie indziej, zapasowo zmienna MAPGEN_KOD_COMMIT ustawiana przez agenta (tylko szesnastkowy identyfikator)."""
    rodzic = os.path.dirname(KOD_DIR)
    if os.path.basename(os.path.dirname(rodzic)) == 'kod':
        return os.path.basename(rodzic)
    z = os.environ.get('MAPGEN_KOD_COMMIT') or ''
    if 7 <= len(z) <= 64 and all(c in '0123456789abcdef' for c in z):
        return z
    return None


def katalog_budow(base):
    return os.path.join(base, 'budowy')


def lista_budow(base):
    d = katalog_budow(base)
    if not os.path.isdir(d):
        return []
    # tylko nazwy RRRRMMDD-GGMMSS: katalog `.usuwane-<ID>-<pid>` (remove w toku) nie jest budową do wznowienia
    return sorted(n for n in os.listdir(d) if ID_BUDOWY_RE.fullmatch(n) and os.path.isfile(os.path.join(d, n, 'budowa.json')))


def biezaca(base):
    return jl(os.path.join(base, 'biezaca.json'))


def zapisz_biezaca(base, dane):
    """biezaca.json: wskaźnik ostatniej ZWALIDOWANEJ budowy. Wołać wyłącznie po udanej walidacji."""
    jw(os.path.join(base, 'biezaca.json'), dane)


def przytnij(w, maks=MAKS_WIERSZ):
    w = str(w)
    return w if len(w) <= maks else w[:maks] + ' … (+%d znaków, całość w dzienniku)' % (len(w) - maks)


def ogon_pliku(p, n):
    try:
        with open(p, 'rb') as f:
            f.seek(0, 2)
            r = f.tell()
            f.seek(max(0, r - 65536))
            dane = f.read().decode('utf-8', 'replace')
    except OSError:
        return []
    return [przytnij(w) for w in dane.splitlines()[-n:]]


def uzupelnij_path():
    """Dopisuje katalogi Homebrew na KONIEC PATH tego procesu (jeśli istnieją i ich tam nie ma). Proces uruchomiony przez launchd
    ma tylko /usr/bin:/bin:/usr/sbin:/sbin, a osmium i tippecanoe są w /opt/homebrew/bin. Kolejność istniejących wpisów bez zmian."""
    czesci = [x for x in os.environ.get('PATH', '').split(os.pathsep) if x]
    for d in KATALOGI_NARZEDZI:
        if d not in czesci and os.path.isdir(d):
            czesci.append(d)
    os.environ['PATH'] = os.pathsep.join(czesci or ['/usr/bin', '/bin'])


# ---------- blokada ----------
BLOKADA_PROBY, BLOKADA_CO_S = 6, 0.05


class Blokada:
    def __init__(self, path):
        self.path = path
        self.fd = None

    def zajmij(self, info=None):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
        # kilka prób: kto_buduje() (stan.json przy wysyłce na tablet, `status`, `list`) zajmuje plik na ułamek sekundy, żeby
        # sprawdzić, czy budowa trwa; bez ponowienia budowa, `remove` albo `clean` dostawałyby wtedy fałszywe „budowa już trwa”
        for proba in range(BLOKADA_PROBY):
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as e:
                if e.errno not in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                    os.close(fd)
                    raise
                if proba == BLOKADA_PROBY - 1:
                    os.close(fd)
                    raise Zajete()
                time.sleep(BLOKADA_CO_S)
        self.fd = fd
        if info is not None:
            self.opisz(info)
        return self

    def opisz(self, info):
        b = json.dumps(info, ensure_ascii=False).encode()
        os.ftruncate(self.fd, 0)
        os.lseek(self.fd, 0, 0)
        os.write(self.fd, b)

    def zwolnij(self):
        if self.fd is not None:
            try:
                os.ftruncate(self.fd, 0)
            except OSError:
                pass
            fcntl.flock(self.fd, fcntl.LOCK_UN)
            os.close(self.fd)
            self.fd = None


def kto_buduje(base):
    """None gdy żadna budowa nie trwa; inaczej opis z pliku blokady {pid, id, katalog}."""
    p = os.path.join(base, '.budowa.lock')
    if not os.path.exists(p):
        return None
    fd = os.open(p, os.O_RDONLY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError:
            try:
                with open(p) as f:
                    return json.loads(f.read() or '{}')
            except Exception:
                return {}
        fcntl.flock(fd, fcntl.LOCK_UN)
        return None
    finally:
        os.close(fd)


# ---------- źródła i bramki ----------
def build_sources(praca):
    """Źródła z danych budowy: data OSM (build-inputs.json) i wydanie Overture (build-inputs/poi-snapshot)."""
    Z = []
    bi = jl(os.path.join(praca, 'build-inputs.json'), {}) if praca else {}
    ps = jl(os.path.join(praca, 'poi-snapshot.json'), {}) if praca else {}
    bi = bi if isinstance(bi, dict) else {}
    ps = ps if isinstance(ps, dict) else {}
    zr = pakiet.oznacz_zrodla(ps, bi)
    spr = teraz().strftime('%Y-%m-%d %H:%M')
    pl = bi.get('poland') or {}
    pbf_ok = None
    pbf = os.path.join(praca, 'poland.osm.pbf') if praca else None
    if pl.get('sha256') and pbf and os.path.isfile(pbf):
        pbf_ok = os.path.getsize(pbf) == pl.get('bytes')
    osm_wer = zr.get('osm') or (pl.get('replication_timestamp') or '')[:10] or None
    Z.append({'nazwa': 'OSM (PBF)', 'rola': 'graf, kartografia, infrastruktura', 'wersja': osm_wer,
              'stan': ('ok' if (osm_wer and pbf_ok is not False) else ('blad' if pbf_ok is False else 'nieznane')), 'sprawdzono': spr,
              'sha256': (pl.get('sha256') or '')[:12] or None})
    ov = zr.get('overture') or ps.get('release') or ps.get('overture_release') or ps.get('version')
    Z.append({'nazwa': 'Overture Places', 'rola': 'miejsca komercyjne (POI)', 'wersja': ov, 'stan': 'ok' if ov else 'nieznane', 'sprawdzono': spr})
    return Z


def build_gates(base, val):
    att = jl(os.path.join(base, 'mapgen', 'attest.json'), {}) or {}
    G = []

    def g(id_, stan, przyczyna, raport=None):
        G.append({'id': id_, 'stan': stan, 'przyczyna': przyczyna, 'raport': raport})
    ck = (val or {}).get('checks', {}) or {}

    def c(n):
        return (ck.get(n) or {}).get('status')
    if not val:
        for i in ('generator', 'dataset', 'poi'):
            g(i, 'nie_wykonano', 'walidacja jeszcze nie była uruchomiona')
    else:
        gen = [c('gate_pass_zero_blockers'), c('graph_generation_id_recomputed'), c('SHA256SUMS_vs_members')]
        ok = all(x == 'PASS' for x in gen)
        g('generator', 'ok' if ok else 'blad', 'bramka kraju PASS, 0 blokad, graph_generation_id i sumy zgodne' if ok else
          'niezaliczone: ' + ', '.join(n for n, x in zip(('gate', 'gid', 'sumy'), gen) if x != 'PASS'), 'VALIDATION.json')
        fails = [n for n, v in ck.items() if v.get('status') != 'PASS']
        g('dataset', 'ok' if (ck and not fails) else 'blad', 'wszystkie kontrole techniczne PASS (%d)' % len(ck) if (ck and not fails) else
          'FAIL: ' + ', '.join(fails[:4]), 'VALIDATION.json')
        g('poi', 'ok' if c('poi_and_places_nonempty') == 'PASS' else 'blad', (ck.get('poi_and_places_nonempty') or {}).get('detail', 'brak kontroli'), 'VALIDATION.json')
    for i, opis in (('binaria', 'biblioteki natywne w APK: kontrola po stronie wątku Apex'), ('konsument', 'odczyt natywny paczki na T797'),
                    ('odbior', 'odbiór Adriana po jeździe/odczycie')):
        a = att.get(i)
        g(i, a['stan'] if a else 'nie_wykonano', (a.get('note') or opis) if a else opis, a.get('raport') if a else None)
    return G


def pub_check(base, tryb, params=None):
    """Bramka publikacji dla paczki z biezaca.json; wynik zapisywany w BASE/mapgen/bramka_publikacji.json."""
    P = params or wczytaj_params(base)
    why = []
    bz = biezaca(base)
    val = None
    rel = None
    if not bz:
        why.append('brak zwalidowanej paczki (biezaca.json)')
    else:
        pd = os.path.dirname(bz['paczka'])
        val = jl(os.path.join(pd, pakiet.RAPORT_WALIDACJI))
        rel = jl(os.path.join(pd, pakiet.RAPORT_PODPISU))
        e = pakiet.sprawdz_podpisana(pd, P.get('key') or '')
        if e:
            why.append(e)
        elif rel and rel.get('files_sha256') != bz.get('files_sha256'):
            why.append('podpisana paczka ma inne files_sha256 niż zwalidowana (biezaca.json)')
        if tryb == 'publikacja' and rel and rel.get('integration_only'):
            why.append('paczka ma integration_only=true (zgoda tylko na integrację)')
    need = ('generator', 'dataset', 'poi') if tryb == 'integracja' else ('generator', 'dataset', 'poi', 'binaria', 'konsument', 'odbior')
    gm = {g['id']: g for g in build_gates(base, val)}
    for i in need:
        if gm[i]['stan'] != 'ok':
            why.append('bramka %s: %s (%s)' % (i, gm[i]['stan'], gm[i]['przyczyna']))
    w = {'tryb': tryb, 'dozwolone': not why, 'powody': why, 'sprawdzono': iso(), 'budowa': (bz or {}).get('id')}
    jw(os.path.join(base, 'mapgen', 'bramka_publikacji.json'), w)
    return w


# ---------- stan.json ----------
def _oczekiwane(base, bj):
    o = dict(OCZEKIWANE)
    o.update((bj or {}).get('oczekiwane') or {})
    return o


def oczekiwane_z_historii(base, moduly_oczek):
    """Szacunek czasu etapu: z ostatniej udanej (bieżącej) budowy, inaczej OCZEKIWANE_S modułu, inaczej domyślny."""
    o = dict(OCZEKIWANE)
    o.update({k: v for k, v in moduly_oczek.items() if isinstance(v, (int, float)) and v > 0})
    bz = biezaca(base)
    if bz and bz.get('id'):
        for k in KLUCZE:
            e = jl(os.path.join(katalog_budow(base), bz['id'], 'etapy', k + '.json'), {}) or {}
            if e.get('stan') == 'zrobiony' and isinstance(e.get('s'), (int, float)) and e['s'] > 0:
                o[k] = int(e['s'])
    return o


def renderuj_stan(base, dyn=None, trwa=None, w_tle=False):
    """Składa stan.json z plików na dysku (+ bieżący etap z pamięci silnika, gdy dyn podany). w_tle: rozmiary na dysku
    przeliczane w osobnym wątku (wątek stanu trwającej budowy), inaczej najwyżej raz na 10 min w tym wywołaniu."""
    budowy = lista_budow(base)
    bid = (dyn or {}).get('id') or (budowy[-1] if budowy else None)
    kat = os.path.join(katalog_budow(base), bid) if bid else None
    bj = (jl(os.path.join(kat, 'budowa.json'), {}) or {}) if kat else {}
    bz = biezaca(base)
    if trwa is None:
        trwa = dyn is not None or bool(kto_buduje(base))
    oczek = _oczekiwane(base, bj)
    przebieg = bj.get('przebieg') or {}
    etap = (dyn or {}).get('etap') if trwa else None
    kroki = []
    done = cur = 0.0
    nr = None
    for i, k in enumerate(KLUCZE):
        e = (jl(os.path.join(kat, 'etapy', k + '.json'), {}) or {}) if kat else {}
        exp = int(oczek.get(k) or 0)
        st = przebieg.get(k) or 'oczekuje'
        s = e.get('s') if st in ('zrobiony', 'pominiety', 'blad') else 0
        szcz = e.get('szczegol') if st in ('zrobiony', 'pominiety', 'blad') else None
        if k == etap:
            st = 'trwa'
            el = time.time() - (dyn.get('etap_t0') or time.time())
            s = int(el)
            szcz = dyn.get('szczegol')
            cur = min(el, exp * 0.95)
            nr = i + 1
        elif st in ('zrobiony', 'pominiety'):
            done += exp
        if st == 'oczekuje' and e.get('stan') == 'zatrzymany':
            szcz = 'zatrzymany'
        if nr is None and st in ('oczekuje', 'blad'):
            nr = i + 1
        kroki.append({'krok': k, 'nazwa': (bj.get('nazwy') or {}).get(k) or NAZWY[k], 'stan': st, 's': int(s or 0), 'oczekiwane_s': exp, 'szczegol': szcz})
    tot = float(sum(int(oczek.get(k) or 0) for k in KLUCZE)) or 1.0
    stan_b = bj.get('stan')
    if not bid:
        status = 'bezczynny'
    elif trwa and stan_b == 'buduje':
        status = 'zatrzymywanie' if os.path.exists(os.path.join(kat, 'STOP')) else 'buduje'
    elif stan_b == 'buduje':
        status = 'zatrzymana'      # proces zakończył się nieoczekiwanie (brak blokady)
    elif stan_b == 'blad':
        status = 'blad'
    elif stan_b == 'zatrzymana':
        status = 'zatrzymana'
    elif stan_b == 'zwalidowana' and bz and bz.get('id') == bid:
        status = 'czeka_na_podpis'
    else:
        status = 'bezczynny'
    # paczka: zawsze z biezaca.json (+ raport podpisu), żeby późniejsza budowa nie „odpodpisała” bieżącej paczki
    paczka = {'sha256': None, 'format_grafu': FORMAT_GRAFU, 'graph_generation_id': None, 'files_sha256': None,
              'release_approval_id': None, 'integration_only': True, 'podpisana': False, 'bytes': None}
    bramka = None
    if bz:
        pd = os.path.dirname(bz.get('paczka') or '')
        rel = jl(os.path.join(pd, pakiet.RAPORT_PODPISU)) if pd else None
        podp = bool(rel and rel.get('signature_verified') and rel.get('files_sha256') == bz.get('files_sha256'))
        pz = os.path.join(pd, (rel or {}).get('archive') or pakiet.NAZWA_PACZKI) if pd else None
        paczka.update({'sha256': (rel or {}).get('archive_sha256') if podp else bz.get('sha256'), 'graph_generation_id': bz.get('graph_generation_id'),
                       'files_sha256': bz.get('files_sha256'), 'release_approval_id': bz.get('release_approval_id'),
                       'integration_only': bz.get('integration_only', True), 'podpisana': podp,
                       'bytes': os.path.getsize(pz) if pz and os.path.isfile(pz) else None, 'budowa': bz.get('id')})
        b = jl(os.path.join(base, 'mapgen', 'bramka_publikacji.json'))
        if b and b.get('budowa') == bz.get('id'):
            bramka = b
        if status == 'czeka_na_podpis' and podp:
            status = 'gotowa_do_publikacji' if (bramka and bramka.get('dozwolone')) else 'bezczynny'
    if not bramka:
        bramka = {'tryb': 'integracja', 'dozwolone': False, 'powody': ['bramka nie była sprawdzona dla bieżącej paczki'], 'sprawdzono': None}
    if status in ('czeka_na_podpis', 'gotowa_do_publikacji'):
        procent = 100
    else:
        procent = int(100 * (done + cur) / tot)
    rest = max(0.0, tot - done - cur) if status in ('buduje', 'zatrzymywanie') else 0
    val = None
    if kat:
        val = jl(os.path.join(kat, 'paczka', pakiet.RAPORT_WALIDACJI))
    if not val and bz:
        val = jl(os.path.join(os.path.dirname(bz.get('paczka') or ''), pakiet.RAPORT_WALIDACJI))
    praca = os.path.join(kat, 'praca') if kat else None
    if (not praca or not os.path.isdir(praca)) and bz:
        praca = os.path.join(katalog_budow(base), bz.get('id') or '', 'praca')
    # etap 2 kontraktu (p. 9.2): tablet, historia budów, dysk; błąd tu nie może zepsuć stan.json (pola wtedy bez danych)
    import porzadki   # noqa: E402 - tu, bo porzadki i tablet importują silnik
    import tablet     # noqa: E402
    try:
        tab = tablet.stan_tabletu(base, bz)
    except Exception:   # noqa: BLE001
        tab = {'stan': 'brak', 'budowa': (bz or {}).get('id'), 'plik': None, 'procent': None, 'komunikat': None, 'czas': None}
    try:
        rozm = porzadki.rozmiary(base, w_tle=w_tle)
    except Exception:   # noqa: BLE001
        rozm = {}
    try:
        historia = porzadki.opisy_budow(base, rozm)
    except Exception:   # noqa: BLE001
        historia = []
    dysk = porzadki.dysk(base, rozm)
    d = {
        'status': status, 'generator': 'mapgen', 'wersja_kontraktu': WERSJA_KONTRAKTU, 'region': 'polska', 'aktualizacja': iso(),
        'miernik': 'etapy x oczekiwany czas (z ostatniej udanej budowy, gdy jest); to szacunek',
        'budowa': {'id': bid, 'start': bj.get('start'), 'kod_commit': bj.get('kod_commit'), 'katalog': kat} if bid else None,
        'postep': {'procent': procent, 'nr_kroku': nr or len(KLUCZE), 'kroków': len(KLUCZE), 'pozostalo_s': int(rest),
                   'koniec': (datetime.datetime.now() + datetime.timedelta(seconds=rest)).strftime('%H:%M') if status in ('buduje', 'zatrzymywanie') else None,
                   'kroki': kroki},
        'zrodla': build_sources(praca),
        'bramki': build_gates(base, val),
        'paczka': paczka,
        'bramka_publikacji': bramka,
        'blad': bj.get('blad') if status == 'blad' else None,
        'blad_szczegoly': bj.get('blad_szczegoly') if status == 'blad' else None,
        'dziennik_ogon': ogon_pliku(os.path.join(kat, 'dziennik.log'), OGON_DZIENNIKA) if kat else [],
        'decyzja': _decyzja(status, bj, bramka, przebieg, paczka, tab),
        'tablet': tab,
        'budowy': historia,
        'dysk': dysk,
    }
    stary = jl(os.path.join(base, 'stan.json'), {}) or {}
    if isinstance(stary, dict) and 'podpis' in stary:
        d['podpis'] = stary['podpis']   # pole agenta: zachowujemy
    return d


def _decyzja(status, bj, bramka, przebieg, paczka=None, tab=None):
    if status == 'buduje':
        return 'trwa budowa; nic nie trzeba robić'
    if status == 'zatrzymywanie':
        return 'zatrzymuję budowę (czekam na zakończenie procesu etapu)'
    if status == 'zatrzymana':
        if bj.get('stan') == 'buduje':
            return 'budowa przerwana nieoczekiwanie (proces zakończył się bez zapisu stanu); „Wznów” kontynuuje od pierwszego niezaliczonego etapu'
        return 'budowa zatrzymana; „Wznów” kontynuuje od pierwszego niezaliczonego etapu'
    if status == 'blad':
        return bj.get('decyzja') or 'popraw przyczynę z blad_szczegoly i wybierz „Wznów”; zaliczone etapy zostaną pominięte'
    if status == 'czeka_na_podpis':
        return 'paczka zwalidowana, czeka na podpis („Podpisz paczkę”)'
    if status == 'gotowa_do_publikacji':
        pk = paczka or {}
        if pk.get('podpisana') and pk.get('integration_only') is not False:
            # KONTRAKT.md p. 9.2: paczka integration_only po podpisie jest tylko na tablet Adriana
            d = 'paczka ' + DECYZJA_TYLKO_TABLET
            t = tab or {}
            if t.get('stan') == 'wyslano':
                d += '; jest już na tablecie (%s)' % (t.get('plik') or '')
            elif t.get('stan') == 'trwa':
                d += '; trwa wysyłka na tablet (%s%%)' % (t.get('procent') or 0)
            elif t.get('stan') == 'blad':
                d += '; ostatnia wysyłka na tablet nieudana: %s' % (t.get('komunikat') or '')
            return d
        return 'paczka podpisana; bramka (%s) pozwala' % bramka.get('tryb')
    if bj.get('stan') == 'zwalidowana' and bramka and not bramka.get('dozwolone'):
        return 'paczka podpisana, ale bramka nie pozwala: ' + '; '.join(bramka.get('powody') or [])
    return 'brak trwającej budowy; „Zbuduj mapę od zera” zaczyna nową'


def zapisz_stan(base, dyn=None, trwa=None, w_tle=False):
    d = renderuj_stan(base, dyn, trwa, w_tle=w_tle)
    jw(os.path.join(base, 'stan.json'), d)
    return d


# ---------- kontekst etapu ----------
class Ctx:
    """Kontekst przekazywany etapowi (KONTRAKT.md p. 5)."""

    def __init__(self, silnik, klucz):
        self._s = silnik
        self.klucz = klucz
        self.base = silnik.base
        self.budowa = silnik.kat
        self.praca = os.path.join(silnik.kat, 'praca')
        self.wejscia_dir = os.path.join(silnik.kat, 'wejscia')
        self.paczka = os.path.join(silnik.kat, 'paczka')
        self.zasoby = os.path.join(silnik.base, 'zasoby')
        self.kod = KOD_DIR
        self.operator = os.path.join(KOD_DIR, 'operator')
        self.params = silnik.params
        self.id = silnik.id

    def log(self, tekst):
        self._s.log(tekst, self.klucz)

    def szczegol(self, tekst):
        self._s.ustaw_szczegol(tekst)
        self._s.sprawdz_stop()

    def wynik(self, klucz):
        e = jl(os.path.join(self.budowa, 'etapy', klucz + '.json'), {}) or {}
        return e.get('wynik') or {}

    def sha256(self, plik):
        return sha256_pliku(plik)

    def sha256_katalogu(self, katalog):
        return sha256_katalogu(katalog)

    def sprawdz_stop(self):
        self._s.sprawdz_stop()

    def sh(self, cmd, env=None, cwd=None):
        return self._s.sh(cmd, env=env, cwd=cwd, klucz=self.klucz)


# ---------- silnik ----------
class Silnik:
    def __init__(self, base=None, etapy_pakiet='etapy', wyjscie=None):
        self.base = os.path.abspath(base or base_dir())
        self.etapy_pakiet = etapy_pakiet
        self.wyjscie = wyjscie or (lambda t: print(t, flush=True))
        self.id = None
        self.kat = None
        self.params = {}
        self._loglock = threading.Lock()
        self._log_f = None
        self._ogon = collections.deque(maxlen=OGON_ETAPU)
        self._dyn = {}
        self._dynlock = threading.Lock()
        self._zmiana = threading.Event()
        self._koniec = threading.Event()
        self._w_pythonie = False
        self._stop = False
        self._samosygnal = False

    # --- dziennik i stan ---
    def log(self, tekst, klucz=None):
        t = datetime.datetime.now().strftime('%H:%M:%S')
        for ln in str(tekst).splitlines() or ['']:
            w = '%s [%s] %s' % (t, klucz or '-', ln)
            with self._loglock:
                if self._log_f:
                    self._log_f.write(w + '\n')
                    self._log_f.flush()
                if klucz:
                    self._ogon.append(w)

    def ustaw_szczegol(self, tekst):
        with self._dynlock:
            self._dyn['szczegol'] = str(tekst)
        self._zmiana.set()

    def _dyn_kopia(self):
        with self._dynlock:
            return dict(self._dyn)

    def zapisz_stan(self):
        try:
            zapisz_stan(self.base, self._dyn_kopia(), trwa=True, w_tle=True)
        except Exception as e:  # stan.json nie może zatrzymać budowy; zostaje poprzedni (atomowy) plik
            self.log('nie udało się zapisać stan.json: %s: %s' % (type(e).__name__, e))

    def _watek(self):
        ostatni = 0.0
        while not self._koniec.is_set():
            self._zmiana.wait(1.0)
            zm = self._zmiana.is_set()
            self._zmiana.clear()
            if self._koniec.is_set():
                break
            stop = self._jest_stop()
            if stop and self._w_pythonie and not self._samosygnal:
                self._samosygnal = True   # etap w czystym Pythonie: przerwij go sygnałem do siebie
                try:
                    os.kill(os.getpid(), signal.SIGTERM)
                except OSError:
                    pass
            if zm or stop or time.time() - ostatni >= CO_ILE_S:
                self.zapisz_stan()
                ostatni = time.time()

    def _bj(self):
        return jl(os.path.join(self.kat, 'budowa.json'), {}) or {}

    def _bj_zmien(self, **kw):
        bj = self._bj()
        bj.update(kw)
        jw(os.path.join(self.kat, 'budowa.json'), bj)
        self._zmiana.set()
        return bj

    # --- STOP ---
    def _jest_stop(self):
        return self._stop or (self.kat is not None and os.path.exists(os.path.join(self.kat, 'STOP')))

    def sprawdz_stop(self):
        if threading.current_thread() is threading.main_thread() and self._jest_stop():
            raise Zatrzymano()

    def _sygnal(self, signum, frame):
        self._stop = True
        try:
            if self.kat and not os.path.exists(os.path.join(self.kat, 'STOP')):
                open(os.path.join(self.kat, 'STOP'), 'w').close()
        except OSError:
            pass
        if self._w_pythonie:
            self._w_pythonie = False
            raise Zatrzymano()

    # --- polecenia ---
    def sh(self, cmd, env=None, cwd=None, klucz=None):
        if not isinstance(cmd, (list, tuple)) or not cmd:
            raise BladEtapu('ctx.sh: polecenie musi być niepustą listą')
        cmd = [str(c) for c in cmd]
        self.sprawdz_stop()
        e = dict(os.environ)
        if env:
            e.update({str(k): str(v) for k, v in env.items()})
        e.setdefault('PYTHONDONTWRITEBYTECODE', '1')
        self.log('$ ' + ' '.join(cmd) + ('   (w %s)' % cwd if cwd else ''), klucz)
        byl_py = self._w_pythonie
        self._w_pythonie = False
        pgid_plik = os.path.join(self.kat, '.etap.pgid')
        try:
            try:
                p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     env=e, cwd=cwd, start_new_session=True)
            except OSError as ex:
                raise BladEtapu('nie można uruchomić %s: %s' % (cmd[0], ex))
            with open(pgid_plik, 'w') as f:
                f.write(str(p.pid))

            def czytaj():
                for raw in iter(p.stdout.readline, b''):
                    ln = raw.decode('utf-8', 'replace').rstrip('\n').split('\r')[-1]
                    self.log(ln, klucz)
            t = threading.Thread(target=czytaj, daemon=True)
            t.start()
            try:
                self._czekaj(p, klucz)
            except BaseException:
                # przerwanie (Ctrl-C, sygnał): proces etapu jest w osobnej sesji, więc trzeba go zakończyć jawnie
                self._killpg(p.pid, signal.SIGTERM)
                try:
                    p.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    self._killpg(p.pid, signal.SIGKILL)
                raise
            zatrzymany = self._zatrzymany_sh
            t.join(timeout=5)
            p.stdout.close()
            if zatrzymany or self._jest_stop():
                raise Zatrzymano()
            if p.returncode != 0:
                raise BladEtapu('polecenie %s zakończyło się kodem %d (szczegóły w dzienniku)' % (os.path.basename(cmd[0]) + (' ' + os.path.basename(cmd[1]) if len(cmd) > 1 else ''), p.returncode))
            return 0
        finally:
            try:
                os.remove(pgid_plik)
            except OSError:
                pass
            self._w_pythonie = byl_py

    def _czekaj(self, p, klucz):
        self._zatrzymany_sh = False
        t_term = None
        while p.poll() is None:
            if self._jest_stop():
                if not self._zatrzymany_sh:
                    self._zatrzymany_sh = True
                    t_term = time.time()
                    self.log('STOP: wysyłam SIGTERM do grupy procesów etapu', klucz)
                    self._killpg(p.pid, signal.SIGTERM)
                elif time.time() - t_term > 30:
                    self.log('STOP: proces nie zakończył się po 30 s, SIGKILL', klucz)
                    self._killpg(p.pid, signal.SIGKILL)
                    t_term = time.time() + 1e9
            try:
                p.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                pass

    @staticmethod
    def _killpg(pgid, sig):
        try:
            if pgid > 1 and pgid != os.getpgrp():
                os.killpg(pgid, sig)
        except OSError:
            pass

    # --- moduły etapów ---
    def modul(self, klucz):
        nazwa = '%s.%s' % (self.etapy_pakiet, klucz)
        try:
            return importlib.import_module(nazwa)
        except Exception as e:
            raise BladEtapu('nie można wczytać modułu etapu %s: %s: %s (kod mapgen niekompletny? pobierz kod ponownie)' % (nazwa, type(e).__name__, e))

    @staticmethod
    def suma_kodu(mod):
        """Suma kodu etapu: plik modułu etapu + wspólne moduły pakietu etapów (pliki _*.py obok, np. _wspolne.py),
        bo zmiana kodu wspólnego zmienia działanie etapu tak samo jak zmiana jego własnego pliku."""
        f = getattr(mod, '__file__', None)
        if not f or not os.path.isfile(f):
            raise BladEtapu('moduł etapu %s bez pliku źródłowego (nie da się policzyć sumy kodu)' % mod.__name__)
        d = os.path.dirname(f)
        wsp = {n: sha256_pliku(os.path.join(d, n)) for n in sorted(os.listdir(d))
               if n.startswith('_') and n.endswith('.py') and n != '__init__.py' and os.path.isfile(os.path.join(d, n))}
        if not wsp:
            return sha256_pliku(f)
        return hashlib.sha256(json.dumps({'etap': sha256_pliku(f), 'wspolne': wsp}, sort_keys=True).encode()).hexdigest()

    def tozsamosc(self, mod, ctx):
        w = mod.wejscia(ctx)
        if not isinstance(w, dict):
            raise BladEtapu('wejscia() etapu %s musi zwrócić słownik' % ctx.klucz)
        try:
            dok = json.dumps({'wejscia': w, 'kod_etapu': self.suma_kodu(mod)}, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
        except (TypeError, ValueError) as e:
            raise BladEtapu('wejscia() etapu %s zwraca wartości spoza JSON: %s' % (ctx.klucz, e))
        return w, hashlib.sha256(dok.encode('utf-8')).hexdigest()

    # --- budowa ---
    def _nowy_katalog(self):
        while True:
            bid = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
            kat = os.path.join(katalog_budow(self.base), bid)
            try:
                os.makedirs(kat)
                return bid, kat
            except FileExistsError:
                time.sleep(0.3)

    def _usun_stare(self):
        zach = self.params.get('zachowaj_budowy', 2)
        try:
            zach = max(1, int(zach))
        except (TypeError, ValueError):
            zach = 2
        bz = biezaca(self.base) or {}
        budowy = lista_budow(self.base)
        stare = [b for b in budowy if b != bz.get('id')]
        # nowa budowa liczy się do zachowanych: zostaje (zach - 1) najnowszych starych + bieżąca (zwalidowana)
        do_usuniecia = stare[:max(0, len(stare) - (zach - 1))]
        for b in do_usuniecia:
            self.wyjscie('usuwam starą budowę %s (zachowaj_budowy=%d)' % (b, zach))
            shutil.rmtree(os.path.join(katalog_budow(self.base), b), ignore_errors=True)

    def buduj(self, nowa=True, id_=None):
        os.makedirs(self.base, exist_ok=True)
        self.params = wczytaj_params(self.base)
        blok = Blokada(os.path.join(self.base, '.budowa.lock'))
        try:
            blok.zajmij()
        except Zajete:
            self.wyjscie('budowa już trwa')
            return KOD_ZAJETE
        stare_sygnaly = {}
        uzupelnij_path()
        try:
            return self._buduj_z_blokada(blok, nowa, id_, stare_sygnaly)
        except Exception as e:  # błąd silnika (nie etapu), także przed pierwszym etapem: zapisany jako błąd budowy, nie sam traceback
            return self._blad_silnika(e)
        finally:
            for s, h in stare_sygnaly.items():
                signal.signal(s, h)
            self._koniec.set()
            if self._log_f:
                self._log_f.close()
                self._log_f = None
            try:
                zapisz_stan(self.base, None, trwa=False)
            except Exception:
                pass
            blok.zwolnij()

    def _blad_silnika(self, e):
        kom = 'błąd silnika mapgen %s: %s' % (type(e).__name__, e)
        tb = traceback.format_exc()
        self.log(tb)
        if self.kat:
            try:
                self._bj_zmien(stan='blad', koniec=iso(), blad='[silnik] ' + kom,
                               blad_szczegoly={'etap': 'silnik', 'komunikat': kom,
                                               'ogon': [przytnij(w) for w in (list(self._ogon) or tb.splitlines()[-OGON_ETAPU:])]})
            except Exception:
                pass
        self.wyjscie(tb.rstrip())
        self.wyjscie('STOP [silnik] ' + kom)
        return KOD_BLAD

    def _buduj_z_blokada(self, blok, nowa, id_, stare_sygnaly):
        if nowa:
            self._usun_stare()
            self.id, self.kat = self._nowy_katalog()
            for d in ('wejscia', 'praca', 'etapy', 'paczka'):
                os.makedirs(os.path.join(self.kat, d), exist_ok=True)
            jw(os.path.join(self.kat, 'budowa.json'), {'id': self.id, 'start': iso(), 'kod_commit': kod_commit(), 'kod_katalog': KOD_DIR,
                                                     'stan': 'buduje', 'przebieg': {}})
        else:
            budowy = lista_budow(self.base)
            if id_:
                if id_ not in budowy:
                    self.wyjscie('brak budowy %s' % id_)
                    return KOD_BLAD
                bid = id_
            else:
                bid = budowy[-1] if budowy else None
            if not bid:
                self.wyjscie('brak budowy do wznowienia (użyj build --new)')
                return KOD_BLAD
            bj0 = jl(os.path.join(katalog_budow(self.base), bid, 'budowa.json'), {}) or {}
            if bj0.get('stan') == 'zwalidowana':
                self.wyjscie('budowa %s jest już zakończona i zwalidowana; nic do wznowienia (użyj build --new)' % bid)
                return KOD_BLAD
            self.id, self.kat = bid, os.path.join(katalog_budow(self.base), bid)
            for d in ('wejscia', 'praca', 'etapy', 'paczka'):
                os.makedirs(os.path.join(self.kat, d), exist_ok=True)
            try:
                os.remove(os.path.join(self.kat, 'STOP'))
            except OSError:
                pass
            wzn = (bj0.get('wznowienia') or []) + [iso()]
            self._bj_zmien(stan='buduje', przebieg={}, blad=None, blad_szczegoly=None, decyzja=None, koniec=None,
                           wznowienia=wzn, kod_commit=kod_commit(), kod_katalog=KOD_DIR)
        blok.opisz({'pid': os.getpid(), 'id': self.id, 'katalog': self.kat, 'start': iso()})
        self._log_f = open(os.path.join(self.kat, 'dziennik.log'), 'a', encoding='utf-8')
        self.log('=== mapgen %s budowa %s (kod %s, %s)' % ('nowa' if nowa else 'wznowienie', self.id, kod_commit() or KOD_DIR, iso()))
        for s in (signal.SIGTERM,):
            stare_sygnaly[s] = signal.signal(s, self._sygnal)
        if sys.platform == 'darwin' and shutil.which('caffeinate'):
            # Mac nie usypia się w trakcie budowy (dawniej caffeinate -i w MAC-MAP.sh); kończy się razem z tym procesem
            try:
                subprocess.Popen(['caffeinate', '-i', '-w', str(os.getpid())], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                pass
        return self._przebieg()

    def _przebieg(self):
        # nazwy i czasy oczekiwane modułów (moduły, których nie da się wczytać, mają nazwy zapasowe)
        nazwy, oczek_mod, moduly = {}, {}, {}
        for k in KLUCZE:
            try:
                m = self.modul(k)
                moduly[k] = m
                nazwy[k] = getattr(m, 'NAZWA', None) or NAZWY[k]
                oczek_mod[k] = getattr(m, 'OCZEKIWANE_S', None)
            except BladEtapu:
                nazwy[k] = NAZWY[k]
        self._bj_zmien(nazwy=nazwy, oczekiwane=oczekiwane_z_historii(self.base, oczek_mod))
        with self._dynlock:
            self._dyn = {'id': self.id, 'etap': None, 'etap_t0': None, 'szczegol': None}
        watek = threading.Thread(target=self._watek, daemon=True)
        watek.start()
        self.zapisz_stan()
        przebieg = {}
        klucz = None
        try:
            for klucz in KLUCZE:
                self.sprawdz_stop()
                self._ogon.clear()
                plik = os.path.join(self.kat, 'etapy', klucz + '.json')
                with self._dynlock:
                    self._dyn.update(etap=klucz, etap_t0=time.time(), szczegol=None)
                self._zmiana.set()
                t0 = time.time()
                start = iso()
                ctx = Ctx(self, klucz)
                try:
                    mod = moduly.get(klucz) or self.modul(klucz)
                    self._w_pythonie = True
                    w, wsha = self.tozsamosc(mod, ctx)
                    self._w_pythonie = False
                    stary = jl(plik, {}) or {}
                    if stary.get('stan') == 'zrobiony' and stary.get('wejscia_sha256') == wsha:
                        self.log('pominięty: wejścia bez zmian (%s)' % wsha[:16], klucz)
                        self.wyjscie('%s POMINIĘTY %s' % (datetime.datetime.now().strftime('%H:%M:%S'), klucz))
                        przebieg[klucz] = 'pominiety'
                        self._bj_zmien(przebieg=przebieg)
                        continue
                    self.log('START %s (wejścia %s)' % (nazwy.get(klucz), wsha[:16]), klucz)
                    self.wyjscie('%s START %s' % (datetime.datetime.now().strftime('%H:%M:%S'), klucz))
                    self._samosygnal = False
                    self._w_pythonie = True
                    wynik = mod.wykonaj(ctx)
                    self._w_pythonie = False
                    if wynik is None:
                        wynik = {}
                    if not isinstance(wynik, dict):
                        raise BladEtapu('wykonaj() etapu %s musi zwrócić słownik' % klucz)
                    self.sprawdz_stop()
                except Zatrzymano:
                    self._w_pythonie = False
                    jw(plik, {'klucz': klucz, 'nazwa': nazwy.get(klucz), 'stan': 'zatrzymany', 'start': start, 'koniec': iso(), 's': int(time.time() - t0)})
                    raise
                except KeyboardInterrupt:
                    self._w_pythonie = False
                    jw(plik, {'klucz': klucz, 'nazwa': nazwy.get(klucz), 'stan': 'zatrzymany', 'start': start, 'koniec': iso(), 's': int(time.time() - t0)})
                    raise Zatrzymano()
                except Exception as e:
                    self._w_pythonie = False
                    if isinstance(e, BladEtapu):
                        kom = str(e)
                    else:
                        kom = 'nieoczekiwany błąd %s: %s' % (type(e).__name__, e)
                        self.log(traceback.format_exc(), klucz)
                    self.log('BŁĄD: ' + kom, klucz)
                    s = int(time.time() - t0)
                    jw(plik, {'klucz': klucz, 'nazwa': nazwy.get(klucz), 'stan': 'blad', 'blad': kom, 'start': start, 'koniec': iso(), 's': s, 'szczegol': kom})
                    przebieg[klucz] = 'blad'
                    with self._dynlock:
                        self._dyn.update(etap=None)
                    self._bj_zmien(stan='blad', koniec=iso(), przebieg=przebieg, blad='[%s] %s' % (klucz, kom),
                                   blad_szczegoly={'etap': klucz, 'komunikat': kom, 'ogon': [przytnij(w) for w in self._ogon]})
                    self.wyjscie('STOP [%s] %s' % (klucz, kom))
                    return KOD_BLAD
                s = int(time.time() - t0)
                szcz = wynik.get('szczegol')
                jw(plik, {'klucz': klucz, 'nazwa': nazwy.get(klucz), 'stan': 'zrobiony', 'wejscia_sha256': wsha, 'wejscia': w,
                          'start': start, 'koniec': iso(), 's': s, 'szczegol': szcz, 'wynik': wynik})
                przebieg[klucz] = 'zrobiony'
                self.log('KONIEC %s (%d s) %s' % (klucz, s, szcz or ''), klucz)
                self.wyjscie('%s KONIEC %s (%d s)' % (datetime.datetime.now().strftime('%H:%M:%S'), klucz, s))
                self._bj_zmien(przebieg=przebieg)
            with self._dynlock:
                self._dyn.update(etap=None)
            self._bj_zmien(stan='zwalidowana', koniec=iso(), przebieg=przebieg)
            try:
                pub_check(self.base, 'integracja' if self.params.get('integration_only', True) else 'publikacja', self.params)
            except Exception as e:
                self.log('bramka publikacji: %s: %s' % (type(e).__name__, e))
            self.log('=== budowa %s zakończona: paczka zwalidowana, czeka na podpis' % self.id)
            self.wyjscie('GOTOWE: paczka zwalidowana, czeka na podpis (%s)' % os.path.join(self.kat, 'paczka'))
            return KOD_OK
        except Zatrzymano:
            with self._dynlock:
                self._dyn.update(etap=None)
            self.log('=== budowa zatrzymana (etap %s)' % klucz)
            self._bj_zmien(stan='zatrzymana', koniec=iso(), przebieg=przebieg)
            self.wyjscie('ZATRZYMANA na etapie %s' % klucz)
            return KOD_ZATRZYMANA
        finally:
            self._w_pythonie = False
            self._koniec.set()
            self._zmiana.set()
            watek.join(timeout=5)


def zatrzymaj(base=None):
    """Polecenie stop: plik STOP w katalogu trwającej budowy + SIGTERM do grupy procesów etapu
    (gdy etap nie uruchomił procesu: SIGTERM do procesu budowy, który przerwie etap w Pythonie)."""
    base = os.path.abspath(base or base_dir())
    kto = kto_buduje(base)
    if kto is None:
        return 'żadna budowa nie trwa'
    kat = kto.get('katalog')
    if not kat or not os.path.isdir(kat):
        return 'budowa trwa, ale nie znam jej katalogu (spróbuj za chwilę)'
    open(os.path.join(kat, 'STOP'), 'w').close()
    try:
        pg = int(open(os.path.join(kat, '.etap.pgid')).read().strip())
    except (OSError, ValueError):
        pg = None
    if pg:
        Silnik._killpg(pg, signal.SIGTERM)
        return 'STOP zapisany, SIGTERM do grupy procesów etapu %d' % pg
    pid = kto.get('pid')
    if isinstance(pid, int) and pid > 1 and pid != os.getpid():
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    return 'STOP zapisany (budowa %s)' % kto.get('id')
