"""Historia budów, usuwanie budowy, sprzątanie zasobów i rozmiary na dysku (KONTRAKT.md p. 9.1, 9.2). Python 3.9+, tylko biblioteka
standardowa.

Bezpieczeństwo usuwania jest ważniejsze niż wygoda: przy każdej wątpliwości odmowa albo pominięcie z uwagą.
- `remove ID`: ID = ^[0-9]{8}-[0-9]{6}$, katalog istnieje, nie jest dowiązaniem, realpath leży bezpośrednio w realpath(BASE/budowy);
  odmowa dla budowy z biezaca.json, budowy trwającej (blokada; nieczytelny opis blokady = odmowa) i budowy w trakcie wysyłki.
  Katalog najpierw dostaje nazwę `.usuwane-<ID>-<pid>` (pod blokadą budowy, żeby „Wznów” nie podjął go w trakcie), potem kasowanie
  bez śledzenia dowiązań.
- `clean`: tylko BASE/zasoby/osm (PBF + plik .json obok), BASE/zasoby/overture/<wydanie>/ oraz *.part, *.part.json, *.niezgodny-*
  starsze niż 24 h; nigdy prg, glyphs, dem, wiki. Dowiązania są pomijane (nie kasujemy ani ich, ani celu). Do czego odwołują się
  budowy, czytamy z tego, co zapisują etapy: etapy/osm.json (wynik.pbf, wynik.sha256), praca/build-inputs.json (pbf_path,
  poland.sha256, overture_release), praca/przebiegi/osm.json (sha256), etapy/overture.json (wynik.release),
  praca/przebiegi/overture.json (release); z biezaca.json: zrodla.overture i data OSM. Budowa, której odwołań nie da się ustalić,
  wstrzymuje sprzątanie danego rodzaju zasobów (uwaga w wyniku).
- rozmiary: BASE/.rozmiary.json, liczone najwyżej raz na 10 min (stan.json zapisywany co ≤ 30 s nie chodzi po dysku)."""
import json
import os
import re
import shutil
import stat
import sys
import threading
import time

sys.dont_write_bytecode = True

import pakiet  # noqa: E402

KOD_OK, KOD_ODMOWA = 0, 2
ID_RE = re.compile(r'[0-9]{8}-[0-9]{6}')
USUWANE_RE = re.compile(r'\.usuwane-[0-9]{8}-[0-9]{6}-([0-9]+)')
PBF_RE = re.compile(r'poland-([0-9a-f]{16})\.osm\.pbf')
WYDANIE_RE = re.compile(r'(\d{4}-\d{2}-\d{2})\.(\d+)')
NIE_RUSZAJ = ('prg', 'glyphs', 'dem', 'wiki')
WIEK_PART_S = 24 * 3600
CACHE_S = 600
MAKS_BUDOW_W_STANIE = 10
STAN_BUDOWY = {'zwalidowana': 'zrobiona', 'blad': 'blad', 'zatrzymana': 'zatrzymana'}


class Odmowa(Exception):
    pass


def jl(p, d=None):
    return pakiet.wczytaj_json(p, d)


def iso(t=None):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(t))


def gb(n):
    return ('%.1f GB' % ((n or 0) / 1e9)).replace('.', ',')


def katalog_budow(base):
    return os.path.join(base, 'budowy')


def katalog_zasobow(base):
    return os.path.join(base, 'zasoby')


def _wewnatrz(sciezka, korzen):
    k = os.path.realpath(korzen)
    s = os.path.realpath(sciezka)
    return s != k and s.startswith(k.rstrip(os.sep) + os.sep)


def rozmiar_drzewa(p):
    """Suma rozmiarów plików (lstat: dowiązanie liczy się jako dowiązanie, nie jego cel); bez wchodzenia w dowiązane katalogi."""
    try:
        st = os.lstat(p)
    except OSError:
        return 0
    if not stat.S_ISDIR(st.st_mode):
        return st.st_size
    tot = 0
    for root, dirs, files in os.walk(p, followlinks=False):
        for fn in files + [d for d in dirs if os.path.islink(os.path.join(root, d))]:
            try:
                tot += os.lstat(os.path.join(root, fn)).st_size
            except OSError:
                pass
    return tot


def najnowszy_mtime(p):
    """Najpóźniejsza zmiana w drzewie (lstat), żeby nie uznać za stary katalogu .part, do którego właśnie coś się dopisuje."""
    try:
        t = os.lstat(p).st_mtime
    except OSError:
        return time.time()
    if os.path.isdir(p) and not os.path.islink(p):
        for root, dirs, files in os.walk(p, followlinks=False):
            for fn in files + dirs:
                try:
                    t = max(t, os.lstat(os.path.join(root, fn)).st_mtime)
                except OSError:
                    pass
    return t


def _rmtree(p):
    if getattr(shutil.rmtree, 'avoids_symlink_attacks', False):
        shutil.rmtree(p)
        return
    for root, dirs, files in os.walk(p, topdown=False, followlinks=False):
        for fn in files:
            os.unlink(os.path.join(root, fn))
        for d in dirs:
            pd = os.path.join(root, d)
            if os.path.islink(pd):
                os.unlink(pd)
            else:
                os.rmdir(pd)
    os.rmdir(p)


def bezpieczne_usun(sciezka, korzen):
    """Usuwa plik albo katalog `sciezka`, który MUSI leżeć wewnątrz realpath(korzen) i sam nie może być dowiązaniem.
    Katalog kasowany bez śledzenia dowiązań w środku (dowiązanie znika, jego cel zostaje). Odmowa = wyjątek Odmowa."""
    k = os.path.realpath(korzen)
    rodzic = os.path.realpath(os.path.dirname(os.path.abspath(sciezka)))
    nazwa = os.path.basename(os.path.abspath(sciezka))
    if nazwa in ('', '.', '..') or not (rodzic == k or rodzic.startswith(k.rstrip(os.sep) + os.sep)):
        raise Odmowa('ścieżka %s poza %s' % (sciezka, k))
    cel = os.path.join(rodzic, nazwa)
    try:
        st = os.lstat(cel)
    except FileNotFoundError:
        return
    if stat.S_ISLNK(st.st_mode):
        raise Odmowa('%s jest dowiązaniem symbolicznym: nie usuwam' % sciezka)
    if stat.S_ISDIR(st.st_mode):
        _rmtree(cel)
    else:
        os.unlink(cel)


# ---------- budowy ----------
def lista_budow(base):
    d = katalog_budow(base)
    if not os.path.isdir(d):
        return []
    return sorted(n for n in os.listdir(d) if ID_RE.fullmatch(n) and os.path.isfile(os.path.join(d, n, 'budowa.json')))


def _odwolania_budowy(kat):
    """{'osm_sha', 'osm_sciezki', 'overture', 'watpliwe_osm', 'watpliwe_overture'} z plików, które zapisują etapy 2 i 3."""
    o = {'osm_sha': set(), 'osm_sciezki': set(), 'overture': set(), 'watpliwe_osm': None, 'watpliwe_overture': None}
    praca = os.path.join(kat, 'praca')
    zle = []

    def czytaj(p):
        if not os.path.exists(p):
            return {}
        d = jl(p)
        if not isinstance(d, dict):
            zle.append(os.path.relpath(p, kat))
            return {}
        return d
    eo = czytaj(os.path.join(kat, 'etapy', 'osm.json'))
    ev = czytaj(os.path.join(kat, 'etapy', 'overture.json'))
    bi = czytaj(os.path.join(praca, 'build-inputs.json'))
    po = czytaj(os.path.join(praca, 'przebiegi', 'osm.json'))
    pv = czytaj(os.path.join(praca, 'przebiegi', 'overture.json'))
    if zle:
        o['watpliwe_osm'] = o['watpliwe_overture'] = 'nieczytelne: ' + ', '.join(zle)
    wo = eo.get('wynik') if isinstance(eo.get('wynik'), dict) else {}
    wv = ev.get('wynik') if isinstance(ev.get('wynik'), dict) else {}
    for s in (wo.get('sha256'), (bi.get('poland') or {}).get('sha256') if isinstance(bi.get('poland'), dict) else None, po.get('sha256')):
        if isinstance(s, str) and re.fullmatch(r'[0-9a-f]{64}', s):
            o['osm_sha'].add(s)
    for s in (wo.get('pbf'), bi.get('pbf_path')):
        if isinstance(s, str) and s:
            o['osm_sciezki'].add(os.path.abspath(s))
            o['osm_sciezki'].add(os.path.realpath(s))
    for r in (wv.get('release'), bi.get('overture_release'), pv.get('release')):
        if isinstance(r, str) and r:
            o['overture'].add(r)
    if eo.get('stan') == 'zrobiony' and not o['osm_sha'] and not o['osm_sciezki']:
        o['watpliwe_osm'] = 'etap osm zrobiony, ale bez zapisanego pliku PBF'
    if ev.get('stan') == 'zrobiony' and not o['overture']:
        o['watpliwe_overture'] = 'etap overture zrobiony, ale bez zapisanego wydania'
    return o


def odwolania(base):
    """Odwołania wszystkich istniejących budów i biezaca.json do zasobów + lista wątpliwości (wstrzymują sprzątanie rodzaju)."""
    R = {'osm_sha': set(), 'osm_sciezki': set(), 'osm_daty': set(), 'overture': set(), 'watpliwe_osm': [], 'watpliwe_overture': []}
    kb = katalog_budow(base)
    nazwy = sorted(os.listdir(kb)) if os.path.isdir(kb) else []
    if os.path.lexists(kb) and not os.path.isdir(kb):
        # np. dowiązanie do odłączonego dysku: budowy istnieją, tylko ich teraz nie widać, więc nie wiemy, czego używają
        R['watpliwe_osm'].append('BASE/budowy nie jest dostępnym katalogiem')
        R['watpliwe_overture'].append('BASE/budowy nie jest dostępnym katalogiem')
    for n in nazwy:
        kat = os.path.join(kb, n)
        if not ID_RE.fullmatch(n):
            # katalog o innej nazwie z budowa.json (ręczna kopia albo zmieniona nazwa budowy) też chroni swoje zasoby;
            # `.usuwane-…` to budowa, której usunięcie użytkownik już potwierdził
            if USUWANE_RE.fullmatch(n) or os.path.islink(kat) or not os.path.isfile(os.path.join(kat, 'budowa.json')):
                continue
            o = _odwolania_budowy(kat)
            for k in ('osm_sha', 'osm_sciezki', 'overture'):
                R[k] |= o[k]
            for k in ('watpliwe_osm', 'watpliwe_overture'):
                if o[k]:
                    R[k].append('%s: %s' % (n, o[k]))
            continue
        if os.path.islink(kat) or not os.path.isdir(kat):
            R['watpliwe_osm'].append('%s: nie jest zwykłym katalogiem' % n)
            R['watpliwe_overture'].append('%s: nie jest zwykłym katalogiem' % n)
            continue
        if not os.path.isfile(os.path.join(kat, 'budowa.json')):
            R['watpliwe_osm'].append('%s: katalog budowy bez budowa.json' % n)
            R['watpliwe_overture'].append('%s: katalog budowy bez budowa.json' % n)
            continue
        o = _odwolania_budowy(kat)
        for k in ('osm_sha', 'osm_sciezki', 'overture'):
            R[k] |= o[k]
        if o['watpliwe_osm']:
            R['watpliwe_osm'].append('%s: %s' % (n, o['watpliwe_osm']))
        if o['watpliwe_overture']:
            R['watpliwe_overture'].append('%s: %s' % (n, o['watpliwe_overture']))
    bz_p = os.path.join(base, 'biezaca.json')
    bz = jl(bz_p)
    if os.path.exists(bz_p) and not isinstance(bz, dict):
        R['watpliwe_osm'].append('nieczytelny biezaca.json')
        R['watpliwe_overture'].append('nieczytelny biezaca.json')
    elif isinstance(bz, dict):
        zr = bz.get('zrodla') if isinstance(bz.get('zrodla'), dict) else {}
        if isinstance(zr.get('overture'), str):
            R['overture'].add(zr['overture'])
        if isinstance(zr.get('osm'), str):
            R['osm_daty'].add(zr['osm'][:10])
    return R


# ---------- sprzątanie zasobów ----------
def _klucz_wydania(n):
    m = WYDANIE_RE.fullmatch(n)
    return (m.group(1), int(m.group(2))) if m else None


def plan_sprzatania(base, teraz=None):
    """Co `clean` usunąłby teraz: {'usuniete': [{'sciezka','bytes'}], 'zwolniono_bytes', 'uwagi': [...]}. Niczego nie kasuje."""
    teraz = time.time() if teraz is None else teraz
    zas = katalog_zasobow(base)
    out, uwagi = [], []
    if not os.path.isdir(zas) or os.path.islink(zas):
        if os.path.islink(zas):
            uwagi.append('BASE/zasoby jest dowiązaniem: nie sprzątam')
        return {'usuniete': [], 'zwolniono_bytes': 0, 'uwagi': uwagi}
    R = odwolania(base)
    wybrane = set()

    def dodaj(p, b):
        out.append({'sciezka': p, 'bytes': b})
        wybrane.add(os.path.abspath(p))

    # OSM: poland-<sha16>.osm.pbf (+ .json obok); zostają: używane przez budowy/biezaca.json i najnowszy
    osm = os.path.join(zas, 'osm')
    if os.path.isdir(osm) and not os.path.islink(osm):
        if R['watpliwe_osm']:
            uwagi.append('PBF nie sprzątam, bo nie wiem, których używa budowa: ' + '; '.join(R['watpliwe_osm']))
        else:
            pliki = []
            for e in os.scandir(osm):
                m = PBF_RE.fullmatch(e.name)
                if not m:
                    continue
                if e.is_symlink() or not e.is_file(follow_symlinks=False):
                    uwagi.append('pomijam %s: nie jest zwykłym plikiem' % e.path)
                    continue
                meta = jl(e.path + '.json', {})
                meta = meta if isinstance(meta, dict) else {}
                pliki.append((e.stat(follow_symlinks=False).st_mtime, e.path, m.group(1), meta))
            pliki.sort()
            for i, (mt, p, sha16, meta) in enumerate(pliki):
                if i == len(pliki) - 1:
                    continue        # najnowszy zostaje zawsze
                uzyty = (os.path.abspath(p) in R['osm_sciezki'] or os.path.realpath(p) in R['osm_sciezki']
                         or any(s.startswith(sha16) for s in R['osm_sha']) or meta.get('sha256') in R['osm_sha']
                         or (isinstance(meta.get('replication_timestamp'), str) and meta['replication_timestamp'][:10] in R['osm_daty']))
                if uzyty:
                    continue
                dodaj(p, os.lstat(p).st_size)
                tow = p + '.json'
                if os.path.isfile(tow) and not os.path.islink(tow):
                    dodaj(tow, os.lstat(tow).st_size)
    # Overture: BASE/zasoby/overture/<wydanie>/; zostają: używane i najnowsze
    ov = os.path.join(zas, 'overture')
    if os.path.isdir(ov) and not os.path.islink(ov):
        if R['watpliwe_overture']:
            uwagi.append('wydań Overture nie sprzątam, bo nie wiem, których używa budowa: ' + '; '.join(R['watpliwe_overture']))
        else:
            wyd = []
            for e in os.scandir(ov):
                k = _klucz_wydania(e.name)
                if not k:
                    continue
                if e.is_symlink() or not e.is_dir(follow_symlinks=False):
                    uwagi.append('pomijam %s: nie jest zwykłym katalogiem' % e.path)
                    continue
                wyd.append((k, e.name, e.path))
            wyd.sort()
            for i, (k, n, p) in enumerate(wyd):
                if i == len(wyd) - 1 or n in R['overture']:
                    continue
                dodaj(p, rozmiar_drzewa(p))
    # *.part, *.part.json, *.niezgodny-* starsze niż 24 h (poza prg, glyphs, dem, wiki)

    def szukaj(katalog, glebokosc):
        try:
            wpisy = list(os.scandir(katalog))
        except OSError:
            return
        for e in wpisy:
            if katalog == zas and e.name in NIE_RUSZAJ:
                continue
            if os.path.abspath(e.path) in wybrane:
                continue
            smiec = e.name.endswith('.part') or e.name.endswith('.part.json') or '.niezgodny-' in e.name
            if e.is_symlink():
                if smiec:
                    uwagi.append('pomijam %s: dowiązanie' % e.path)
                continue
            if smiec:
                if teraz - najnowszy_mtime(e.path) > WIEK_PART_S:
                    dodaj(e.path, rozmiar_drzewa(e.path))
                continue
            if e.is_dir(follow_symlinks=False) and glebokosc < 4:
                szukaj(e.path, glebokosc + 1)
    szukaj(zas, 0)
    return {'usuniete': out, 'zwolniono_bytes': sum(x['bytes'] for x in out), 'uwagi': uwagi}


# ---------- niedokończone usuwanie budowy ----------
def _pid_zyje(pid):
    if pid == os.getpid():
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def niedokonczone_usuwanie(base):
    """Katalogi BASE/budowy/.usuwane-<ID>-<pid> po przerwanym `remove` (proces zabity, limit czasu agenta, restart Maca):
    użytkownik potwierdził ich usunięcie, a nie widać ich już w żadnej liście, więc bez tego ~100 GB zostawałoby na zawsze.
    Tylko zwykłe katalogi (nie dowiązania), których proces `remove` już nie żyje."""
    kb = katalog_budow(base)
    out = []
    try:
        wpisy = sorted(os.scandir(kb), key=lambda e: e.name)
    except OSError:
        return out
    for e in wpisy:
        m = USUWANE_RE.fullmatch(e.name)
        if not m or e.is_symlink() or not e.is_dir(follow_symlinks=False) or _pid_zyje(int(m.group(1))):
            continue
        out.append(e.path)
    return out


def dokoncz_usuwanie(base):
    """Kasuje katalogi z niedokonczone_usuwanie(). Zwraca (usuniete [{'sciezka','bytes'}], bledy [tekst])."""
    kb = katalog_budow(base)
    usuniete, bledy = [], []
    for p in niedokonczone_usuwanie(base):
        b = rozmiar_drzewa(p)
        try:
            bezpieczne_usun(p, kb)
            usuniete.append({'sciezka': p, 'bytes': b})
        except (Odmowa, OSError) as e:
            bledy.append('%s: %s' % (p, e))
    return usuniete, bledy


def sprzataj(base, na_sucho=False):
    """Polecenie clean. Zwraca (kod, wynik). Pod blokadą budowy (nowa budowa nie wystartuje w trakcie); trwająca budowa = odmowa."""
    import silnik
    base = os.path.abspath(base)
    if na_sucho:
        plan = plan_sprzatania(base)
        for p in niedokonczone_usuwanie(base):
            plan['usuniete'].append({'sciezka': p, 'bytes': rozmiar_drzewa(p)})
        plan['zwolniono_bytes'] = sum(x['bytes'] for x in plan['usuniete'])
        return KOD_OK, plan
    blok = silnik.Blokada(os.path.join(base, '.budowa.lock'))
    try:
        blok.zajmij({'pid': os.getpid(), 'sprzatanie': True, 'start': iso()})
    except silnik.Zajete:
        return KOD_ODMOWA, {'blad': 'trwa budowa: sprzątanie zasobów po jej zakończeniu', 'usuniete': [], 'zwolniono_bytes': 0}
    try:
        plan = plan_sprzatania(base)
        zas = katalog_zasobow(base)
        usuniete, bledy = [], []
        for x in plan['usuniete']:
            try:
                bezpieczne_usun(x['sciezka'], zas)
                usuniete.append(x)
            except (Odmowa, OSError) as e:
                bledy.append('%s: %s' % (x['sciezka'], e))
        u2, b2 = dokoncz_usuwanie(base)      # resztki po przerwanym `remove` (usunięcie potwierdzone wcześniej)
        usuniete += u2
        bledy += b2
        wynik = {'usuniete': usuniete, 'zwolniono_bytes': sum(x['bytes'] for x in usuniete), 'uwagi': plan['uwagi'] + bledy}
        uniewaznij_rozmiary(base)
        return (KOD_ODMOWA if bledy else KOD_OK), wynik
    finally:
        blok.zwolnij()


# ---------- usuwanie budowy ----------
def usun_budowe(base, id_):
    """Polecenie remove ID. Zwraca (kod, komunikat, bajty)."""
    import silnik
    import tablet
    base = os.path.abspath(base)
    if not isinstance(id_, str) or not ID_RE.fullmatch(id_):
        return KOD_ODMOWA, 'ODMOWA: %r to nie jest identyfikator budowy (RRRRMMDD-GGMMSS)' % (id_,), 0
    kb = katalog_budow(base)
    kat = os.path.join(kb, id_)
    if not os.path.lexists(kat):
        return KOD_ODMOWA, 'ODMOWA: nie ma budowy %s' % id_, 0
    if os.path.islink(kat):
        return KOD_ODMOWA, 'ODMOWA: %s jest dowiązaniem symbolicznym, nie katalogiem budowy' % id_, 0
    if not os.path.isdir(kat):
        return KOD_ODMOWA, 'ODMOWA: %s nie jest katalogiem' % id_, 0
    rk = os.path.realpath(kb)
    if os.path.realpath(kat) != os.path.join(rk, id_) or not _wewnatrz(kat, kb):
        return KOD_ODMOWA, 'ODMOWA: katalog budowy %s wychodzi poza %s' % (id_, rk), 0
    blok = silnik.Blokada(os.path.join(base, '.budowa.lock'))
    mam_blokade = False
    try:
        try:
            blok.zajmij({'pid': os.getpid(), 'usuwanie': id_, 'start': iso()})
            mam_blokade = True
        except silnik.Zajete:
            kto = silnik.kto_buduje(base)
            if not isinstance(kto, dict) or not kto.get('id') or kto.get('id') == id_:
                return KOD_ODMOWA, 'ODMOWA: budowa %s właśnie trwa (albo nie wiem, która trwa): usuń po jej zakończeniu' % id_, 0
        bz = silnik.biezaca(base)
        if os.path.exists(os.path.join(base, 'biezaca.json')) and not isinstance(bz, dict):
            return KOD_ODMOWA, 'ODMOWA: biezaca.json jest nieczytelny, więc nie wiem, która budowa jest bieżąca', 0
        if isinstance(bz, dict) and bz.get('id') == id_:
            return KOD_ODMOWA, 'ODMOWA: %s to bieżąca paczka (biezaca.json): nie usuwam' % id_, 0
        if isinstance(bz, dict):
            if not isinstance(bz.get('id'), str) or not ID_RE.fullmatch(bz['id']):
                return KOD_ODMOWA, 'ODMOWA: biezaca.json nie ma czytelnego id budowy, więc nie wiem, która budowa jest bieżąca', 0
            pk = bz.get('paczka')
            if isinstance(pk, str) and pk and _wewnatrz(pk, kat):
                return KOD_ODMOWA, 'ODMOWA: bieżąca paczka (biezaca.json) leży w katalogu budowy %s: nie usuwam' % id_, 0
        w = tablet.kto_wysyla(base)
        if w is not None and (not isinstance(w, dict) or not w.get('budowa') or w.get('budowa') == id_):
            return KOD_ODMOWA, 'ODMOWA: trwa wysyłka paczki %s na tablet: usuń po jej zakończeniu' % (w.get('budowa') if isinstance(w, dict) and w.get('budowa') else '(nieznanej budowy)'), 0
        bajty = rozmiar_drzewa(kat)
        tmp = os.path.join(kb, '.usuwane-%s-%d' % (id_, os.getpid()))
        try:
            if os.path.lexists(tmp):
                raise OSError('istnieje już %s' % tmp)
            os.rename(kat, tmp)
        except OSError as e:
            return KOD_ODMOWA, 'ODMOWA: nie udało się odłożyć budowy %s do usunięcia (nic nie usunięto): %s' % (id_, e), 0
    finally:
        if mam_blokade:
            blok.zwolnij()
    try:
        bezpieczne_usun(tmp, kb)
    except (Odmowa, OSError) as e:
        return KOD_ODMOWA, 'budowa %s odłożona do %s, ale nie dało się jej do końca usunąć: %s' % (id_, tmp, e), bajty
    dokoncz_usuwanie(base)       # przy okazji resztki po wcześniejszym, przerwanym `remove`
    uniewaznij_rozmiary(base)
    return KOD_OK, 'usunięto budowę %s (%s)' % (id_, gb(bajty)), bajty


# ---------- rozmiary (pamięć podręczna) i pola stan.json ----------
_watek_lock = threading.Lock()
_watek = {'t': None}


def _plik_rozmiarow(base):
    return os.path.join(base, '.rozmiary.json')


def uniewaznij_rozmiary(base):
    try:
        os.remove(_plik_rozmiarow(base))
    except OSError:
        pass


def _licz(base):
    budowy = {b: rozmiar_drzewa(os.path.join(katalog_budow(base), b)) for b in lista_budow(base)}
    try:
        do_zw = plan_sprzatania(base)['zwolniono_bytes'] + sum(rozmiar_drzewa(x) for x in niedokonczone_usuwanie(base))
    except Exception:   # noqa: BLE001 - liczba orientacyjna; brak = None, nie 0
        do_zw = None
    c = {'czas': time.time(), 'budowy': budowy, 'zasoby_bytes': rozmiar_drzewa(katalog_zasobow(base)), 'do_zwolnienia_bytes': do_zw}
    try:
        pakiet.zapisz_json(_plik_rozmiarow(base), c)
    except OSError:
        pass
    return c


def rozmiary(base, wymus=False, w_tle=False):
    """Rozmiary z BASE/.rozmiary.json; przeliczane, gdy starsze niż 10 min albo zmienił się zbiór budów. w_tle=True (wątek stanu
    trwającej budowy): przeliczenie w osobnym wątku, a teraz wynik stary (albo pusty)."""
    c = jl(_plik_rozmiarow(base), {})
    c = c if isinstance(c, dict) and isinstance(c.get('budowy'), dict) else {}
    swiezy = c and time.time() - (c.get('czas') or 0) < CACHE_S and sorted(c['budowy']) == lista_budow(base)
    if swiezy and not wymus:
        return c
    if not w_tle:
        return _licz(base)
    with _watek_lock:
        t = _watek['t']
        if t is None or not t.is_alive():
            t = threading.Thread(target=_licz, args=(base,), daemon=True)
            _watek['t'] = t
            t.start()
    return c


def dysk(base, rozm):
    try:
        s = os.statvfs(base)
        wolne = s.f_bavail * s.f_frsize
    except OSError:
        wolne = None
    b = (rozm or {}).get('budowy')
    return {'wolne_bytes': wolne, 'budowy_bytes': sum(b.values()) if isinstance(b, dict) and b else (0 if b == {} else None),
            'zasoby_bytes': (rozm or {}).get('zasoby_bytes'), 'do_zwolnienia_bytes': (rozm or {}).get('do_zwolnienia_bytes'),
            'policzono': iso(rozm['czas']) if (rozm or {}).get('czas') else None}


def opis_budowy(base, id_, bz, kto, rozm):
    kat = os.path.join(katalog_budow(base), id_)
    bj = jl(os.path.join(kat, 'budowa.json'), {})
    bj = bj if isinstance(bj, dict) else {}
    st = bj.get('stan')
    if st == 'buduje':
        stan_ = 'trwa' if isinstance(kto, dict) and kto.get('id') == id_ else 'zatrzymana'
    else:
        stan_ = STAN_BUDOWY.get(st, 'zatrzymana' if st is None else 'blad')
    pd = os.path.join(kat, 'paczka')
    rel = jl(os.path.join(pd, pakiet.RAPORT_PODPISU), {})
    rel = rel if isinstance(rel, dict) else {}
    sk = jl(os.path.join(pd, pakiet.RAPORT_SKLADANIA), {})
    sk = sk if isinstance(sk, dict) else {}
    biez = isinstance(bz, dict) and bz.get('id') == id_
    o = _odwolania_budowy(kat)
    eo = jl(os.path.join(kat, 'etapy', 'osm.json'), {})
    wo = (eo.get('wynik') or {}) if isinstance(eo, dict) else {}
    bi = jl(os.path.join(kat, 'praca', 'build-inputs.json'), {})
    bi = bi if isinstance(bi, dict) else {}
    zr = {'osm': wo.get('snapshot_date') or bi.get('snapshot_date'),
          'overture': sorted(o['overture'])[-1] if o['overture'] else None}
    if biez and isinstance(bz.get('zrodla'), dict):
        zr.update({k: v for k, v in bz['zrodla'].items() if k in ('osm', 'overture') and v})
    return {'id': id_, 'stan': stan_, 'start': bj.get('start'), 'koniec': bj.get('koniec'),
            'bytes': ((rozm or {}).get('budowy') or {}).get(id_), 'biezaca': biez,
            'podpisana': bool(rel.get('signature_verified')) and (not biez or rel.get('files_sha256') == bz.get('files_sha256')),
            'zrodla': {k: v for k, v in zr.items() if v}, 'files_sha256': (bz.get('files_sha256') if biez else None) or sk.get('files_sha256'),
            'graph_generation_id': (bz.get('graph_generation_id') if biez else None) or sk.get('graph_generation_id'),
            'kod_commit': bj.get('kod_commit'), 'katalog': kat}


def opisy_budow(base, rozm, maks=MAKS_BUDOW_W_STANIE):
    """Budowy najnowsze pierwsze (KONTRAKT.md p. 9.2), najwyżej `maks` (None = wszystkie)."""
    import silnik
    bz = silnik.biezaca(base)
    kto = silnik.kto_buduje(base)
    ids = list(reversed(lista_budow(base)))
    if maks:
        ids = ids[:maks]
    return [opis_budowy(base, b, bz, kto, rozm) for b in ids]


def wynik_json(w):
    return json.dumps(w, ensure_ascii=False, indent=1)
