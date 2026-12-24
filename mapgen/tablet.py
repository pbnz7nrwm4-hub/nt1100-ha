"""Wysyłka podpisanej bieżącej paczki na tablet przez adb (KONTRAKT.md p. 9.1, polecenie `send`). Python 3.9+, biblioteka
standardowa + adb (Android platform-tools).

Zasady:
- wysyłana jest WYŁĄCZNIE paczka z biezaca.json, której podpis przechodzi pakiet.sprawdz_podpisana;
- na tablecie mapgen dotyka tylko dwóch plików tej budowy: /sdcard/Download/APEX-MAP-POLAND-GRAPH2-RC-<ID>.zip.part
  i /sdcard/Download/APEX-MAP-POLAND-GRAPH2-RC-<ID>.zip; niczego nie instaluje, nie uruchamia aplikacji, nie kasuje innych plików;
- plik .part dostaje nową nazwę dopiero po zgodności rozmiaru i SHA-256 policzonego NA TABLECIE;
- każde wywołanie adb idzie przez klasę Adb (zawsze `adb -s <numer>`; testy podstawiają atrapę `adb` w PATH);
- jedyny tekst spoza programu w poleceniach powłoki tabletu to ID budowy, sprawdzone wyrażeniem ^[0-9]{8}-[0-9]{6}$;
- postęp i wynik: BASE/wysylka.json (zapis atomowy); blokada BASE/.wysylka.lock (druga wysyłka = kod 4).
Kody wyjścia: 0 = wysłano i suma zgodna (albo plik już był), 2 = błąd, 4 = wysyłka już trwa, 6 = brak tabletu / kilka urządzeń."""
import errno
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

sys.dont_write_bytecode = True

import pakiet  # noqa: E402

KOD_OK, KOD_BLAD, KOD_ZAJETE, KOD_BRAK_TABLETU = 0, 2, 4, 6
KATALOG_TABLETU = '/sdcard/Download'
PREFIKS = 'APEX-MAP-POLAND-GRAPH2-RC-'
ID_RE = re.compile(r'[0-9]{8}-[0-9]{6}')
SCIEZKA_TABLETU_RE = re.compile(r'/sdcard/Download/[A-Za-z0-9._-]+')
SHA_RE = re.compile(r'(?<![0-9a-fA-F])([0-9a-fA-F]{64})(?![0-9a-fA-F])')
POSTEP_RE = re.compile(r'\[\s*(\d{1,3})%\]')
ZAPAS_B = 1 << 30            # kontrakt: rozmiar paczki + 1 GB wolnego miejsca na tablecie
CO_ILE_S = 10.0              # co ile sekund sprawdzać rozmiar .part na tablecie (adb push przez rurę często nie pisze postępu)
ZAPIS_CO_S = 3.0             # wysylka.json najwyżej co tyle sekund
STAN_CO_S = 30.0             # stan.json (gdy nie trwa budowa) najwyżej co tyle sekund
BEZ_POSTEPU_S = 300.0        # kopiowanie bez przyrostu tak długo = zerwane połączenie
MAKS_PUSH_S = 3 * 3600.0     # 5,6 GB po Wi-Fi przy 1 MB/s to ok. 1,5 h; 3 h = na pewno coś nie tak. Razem z SHA_S musi być krócej niż
                             # limit agenta map na całe `send` (4 h): inaczej agent zabija mapgen, a adb push zostaje bez nadzoru
KROTKI_S = 60.0              # devices, df, stat, mv, rm
SHA_S = 1800.0               # sha256sum 5,6 GB na tablecie: zwykle 1–2 min, wolna karta dużo dłużej
BLOKADA_PROBY, BLOKADA_CO_S = 6, 0.05   # blokadę na ułamek sekundy zajmuje też samo SPRAWDZANIE (kto_wysyla, agent map)

BRAK_TABLETU = 'brak tabletu: podłącz T797 kablem albo włącz adb po Wi-Fi'
NIEAUTORYZOWANY = 'tablet nie zezwolił na debugowanie USB — potwierdź na ekranie tabletu'
OFFLINE = ('tablet jest widoczny, ale nie odpowiada (stan offline): odłącz i podłącz kabel albo wyłącz i włącz debugowanie USB '
           'na tablecie')
BRAK_UPRAWNIEN = 'system nie pozwala programowi adb użyć tabletu (brak uprawnień do USB); podłącz tablet ponownie'


class BladTabletu(Exception):
    def __init__(self, komunikat, kod=KOD_BLAD):
        super().__init__(komunikat)
        self.kod = kod


class Przerwano(BaseException):
    """SIGTERM/SIGINT w trakcie wysyłki (np. agent zatrzymał proces)."""


def iso(t=None):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(t))


def gb(n):
    return ('%.1f GB' % ((n or 0) / 1e9)).replace('.', ',')


def nazwa_pliku(id_):
    if not isinstance(id_, str) or not ID_RE.fullmatch(id_):
        raise BladTabletu('nieprawidłowy identyfikator budowy w biezaca.json: %r' % (id_,))
    return PREFIKS + id_ + '.zip'


def sciezki_na_tablecie(id_):
    cel = KATALOG_TABLETU + '/' + nazwa_pliku(id_)
    part = cel + '.part'
    for s in (cel, part):
        if not SCIEZKA_TABLETU_RE.fullmatch(s):
            raise BladTabletu('niebezpieczna ścieżka na tablecie: %r' % s)
    return cel, part


def q(s):
    """Ścieżka do polecenia powłoki tabletu: tylko bezpieczne znaki (sprawdzone), dodatkowo w apostrofach."""
    if not SCIEZKA_TABLETU_RE.fullmatch(s) and s != KATALOG_TABLETU:
        raise BladTabletu('odmowa: ścieżka spoza %s w poleceniu dla tabletu: %r' % (KATALOG_TABLETU, s))
    return "'" + s + "'"


# ---------- adb ----------
def znajdz_adb(params):
    """adb: params.adb (gdy wpisany: wybór użytkownika), PATH, Homebrew, Android Studio (KONTRAKT.md p. 9.1)."""
    kand = []
    if (params or {}).get('adb'):
        kand.append(os.path.expanduser(str(params['adb'])))
    kand += [shutil.which('adb'), '/opt/homebrew/bin/adb', '/usr/local/bin/adb',
             os.path.expanduser('~/Library/Android/sdk/platform-tools/adb')]
    for k in kand:
        if k and os.path.isfile(k) and os.access(k, os.X_OK):
            return k
    return None


def _killpg(p, sig=signal.SIGTERM):
    try:
        if p.pid > 1 and p.pid != os.getpgrp():
            os.killpg(p.pid, sig)
    except OSError:
        pass


class Adb:
    """Jedyne miejsce, które uruchamia adb. Zawsze `adb -s <numer>` (poza `devices`), każde wywołanie w osobnej grupie procesów."""

    def __init__(self, exe, serial=None):
        self.exe = exe
        self.serial = serial

    def polecenie(self, *args):
        return [self.exe] + (['-s', self.serial] if self.serial else []) + [str(a) for a in args]

    def run(self, args, timeout=KROTKI_S):
        try:
            p = subprocess.Popen(self.polecenie(*args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                 start_new_session=True)
        except OSError as e:
            raise BladTabletu('nie można uruchomić adb (%s): %s' % (self.exe, e))
        try:
            out, _ = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _killpg(p, signal.SIGKILL)
            p.communicate()
            raise BladTabletu('adb %s: brak odpowiedzi po %d s (tablet zajęty albo rozłączony)' % (args[0], timeout))
        except BaseException:
            _killpg(p, signal.SIGKILL)
            raise
        return p.returncode, out.decode('utf-8', 'replace')

    def shell(self, polecenie, timeout=KROTKI_S):
        return self.run(['shell', polecenie], timeout)


def parsuj_urzadzenia(tekst):
    """Wyjście `adb devices -l` -> [{serial, stan, model, urzadzenie}]. Pomija wiersze serwera adb („* daemon …”)."""
    out = []
    for ln in (tekst or '').splitlines():
        ln = ln.strip()
        # komunikaty programu („adb server version … doesn't match”, „adb: …”), ale NIE numery urządzeń po Wi-Fi, które też
        # zaczynają się od „adb-” (adb-R52N…-AbCd._adb-tls-connect._tcp): pominięte urządzenie = paczka mogłaby trafić na inne
        if not ln or ln.startswith('*') or ln.lower().startswith('list of devices') or re.match(r'adb(\s|:)', ln.lower()):
            continue
        cz = ln.split()
        if len(cz) < 2:
            continue
        serial = cz[0]
        if cz[1] == 'no' and len(cz) > 2 and cz[2].startswith('permissions'):
            stan, reszta = 'brak_uprawnien', []
        else:
            stan, reszta = cz[1], cz[2:]
        attrs = {}
        for x in reszta:
            k, _, v = x.partition(':')
            if v and k in ('usb', 'product', 'model', 'device', 'transport_id'):
                attrs[k] = v
        out.append({'serial': serial, 'stan': stan, 'model': attrs.get('model'), 'urzadzenie': attrs.get('device')})
    return out


def wybierz_tablet(urz, serial=None):
    """Jeden tablet gotowy do pracy albo BladTabletu(kod 6) z wyjaśnieniem po polsku. Gdy widać więcej niż jedno urządzenie
    (w dowolnym stanie) i nie wskazano numeru, odmowa: paczka mogłaby trafić na telefon zamiast na tablet."""
    def stan_bledu(u):
        if u['stan'] == 'unauthorized':
            return NIEAUTORYZOWANY
        if u['stan'] == 'offline':
            return OFFLINE
        if u['stan'] == 'brak_uprawnien':
            return BRAK_UPRAWNIEN
        return 'tablet %s jest w stanie „%s” (oczekiwano „device”): uruchom go normalnie i podłącz ponownie' % (skrot(u['serial']), u['stan'])
    if serial:
        u = [x for x in urz if x['serial'] == serial]
        if not u:
            raise BladTabletu('tabletu %s nie widać (adb devices): podłącz T797 kablem albo włącz adb po Wi-Fi' % serial, KOD_BRAK_TABLETU)
        if u[0]['stan'] != 'device':
            raise BladTabletu(stan_bledu(u[0]), KOD_BRAK_TABLETU)
        return u[0]
    if not urz:
        raise BladTabletu(BRAK_TABLETU, KOD_BRAK_TABLETU)
    if len(urz) > 1:
        raise BladTabletu('widać %d urządzenia (%s): zostaw podłączony tylko tablet albo wpisz jego numer w params.json jako tablet_serial'
                          % (len(urz), ', '.join('%s %s' % (x.get('model') or '?', x['serial']) for x in urz)), KOD_BRAK_TABLETU)
    if urz[0]['stan'] != 'device':
        raise BladTabletu(stan_bledu(urz[0]), KOD_BRAK_TABLETU)
    return urz[0]


def skrot(serial):
    s = str(serial or '')
    return s if len(s) <= 8 else s[:4] + '…' + s[-2:]


def opis_tabletu(u):
    return '%s/%s' % ((u.get('model') or u.get('urzadzenie') or 'tablet').replace('_', ' '), skrot(u.get('serial')))


def parsuj_df(tekst):
    """Wolne bajty z `df -k` (toybox: Filesystem 1K-blocks Used Available Use% Mounted on). Kolumna przed „NN%”. None gdy nie wiadomo."""
    for ln in reversed((tekst or '').splitlines()):
        t = ln.split()
        for i, x in enumerate(t):
            if re.fullmatch(r'\d{1,3}%', x) and i >= 1 and t[i - 1].isdigit():
                return int(t[i - 1]) * 1024
    return None


def parsuj_stat_f(tekst):
    """Wolne bajty z `stat -f -c '%a %S'` (wolne bloki, rozmiar bloku). None gdy nie wiadomo."""
    m = re.fullmatch(r'\s*(\d+)\s+(\d+)\s*', tekst or '')
    return int(m.group(1)) * int(m.group(2)) if m else None


def wolne_miejsce(adb):
    kod, out = adb.shell('df -k %s' % q(KATALOG_TABLETU))
    w = parsuj_df(out)
    if w is None:
        kod, out = adb.shell("stat -f -c '%%a %%S' %s" % q(KATALOG_TABLETU))
        w = parsuj_stat_f(out)
    return w


def rozmiar_zdalny(adb, sciezka):
    """Rozmiar pliku na tablecie albo None (brak pliku). Nie zgaduje: wynik musi być samą liczbą."""
    kod, out = adb.shell('stat -c %%s %s' % q(sciezka))
    t = out.strip()
    return int(t) if re.fullmatch(r'\d+', t) else None


def sha_zdalne(adb, sciezka, timeout=SHA_S):
    for prog in ('sha256sum', 'toybox sha256sum'):
        kod, out = adb.shell('%s %s' % (prog, q(sciezka)), timeout=timeout)
        m = SHA_RE.search(out.strip().split('\n')[0] if out.strip() else '')
        if m:
            return m.group(1).lower()
    raise BladTabletu('tablet nie policzył sumy SHA-256 (brak sha256sum i toybox sha256sum?): %s' % out.strip()[-200:])


def usun_part(adb, part):
    if not part.endswith('.part'):
        raise BladTabletu('odmowa: na tablecie wolno usunąć tylko własny plik .part')
    try:
        adb.shell('rm -f %s' % q(part))
    except BladTabletu:
        pass


def usun_zly_cel(adb, cel):
    """Plik docelowy TEJ budowy, o którym wiemy, że ma złą sumę: nie może zostać pod końcową nazwą, gdyby nowe kopiowanie się
    nie udało (ktoś wziąłby go za sprawdzoną paczkę). Wyłącznie /sdcard/Download/APEX-MAP-POLAND-GRAPH2-RC-<ID>.zip."""
    if not re.fullmatch(re.escape(KATALOG_TABLETU + '/' + PREFIKS) + ID_RE.pattern + r'\.zip', cel):
        raise BladTabletu('odmowa: na tablecie wolno usunąć tylko plik paczki tej budowy')
    try:
        adb.shell('rm -f %s' % q(cel))
    except BladTabletu:
        pass


# ---------- blokada i plik wysylka.json ----------
def kto_wysyla(base):
    """None gdy żadna wysyłka nie trwa; inaczej opis z pliku blokady {pid, budowa, start} ({} gdy nieczytelny)."""
    p = os.path.join(base, '.wysylka.lock')
    if not os.path.exists(p):
        return None
    try:
        fd = os.open(p, os.O_RDONLY)
    except OSError:
        return None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError as e:
            if e.errno not in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                raise
            try:
                with open(p) as f:
                    d = json.loads(f.read() or '{}')
                return d if isinstance(d, dict) else {}
            except Exception:
                return {}
        fcntl.flock(fd, fcntl.LOCK_UN)
        return None
    finally:
        os.close(fd)


class Blokada:
    def __init__(self, path):
        self.path = path
        self.fd = None

    def zajmij(self, info):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
        # kilka prób: kto_wysyla() (stan.json trwającej budowy, `status`, `remove`) i agent map zajmują plik na ułamek sekundy,
        # żeby sprawdzić, czy wysyłka trwa; bez ponowienia prawdziwa wysyłka kończyłaby się wtedy po cichu kodem 4
        for proba in range(BLOKADA_PROBY):
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if proba == BLOKADA_PROBY - 1:
                    os.close(fd)
                    return False
                time.sleep(BLOKADA_CO_S)
        self.fd = fd
        self.opisz(info)
        return True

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


def wczytaj_wysylke(base):
    d = pakiet.wczytaj_json(os.path.join(base, 'wysylka.json'))
    return d if isinstance(d, dict) else None


def stan_tabletu(base, bz):
    """Pole `tablet` do stan.json (KONTRAKT.md p. 9.2): tylko dla bieżącej paczki; „trwa” bez żywej wysyłki = przerwana."""
    pusty = {'stan': 'brak', 'budowa': (bz or {}).get('id'), 'plik': None, 'procent': None, 'komunikat': None, 'czas': None}
    w = wczytaj_wysylke(base)
    if not w or not bz or w.get('budowa') != bz.get('id'):
        return pusty
    d = {k: w.get(k) for k in ('stan', 'budowa', 'plik', 'procent', 'komunikat', 'czas', 'tablet', 'bytes')}
    if d['stan'] not in ('trwa', 'wyslano', 'blad'):
        return pusty
    if d['stan'] == 'trwa' and kto_wysyla(base) is None:
        d['stan'] = 'blad'
        d['komunikat'] = 'wysyłka przerwana (proces zakończył się bez zapisu wyniku); wyślij ponownie'
    return d


class Zapis:
    """BASE/wysylka.json (atomowo) + co jakiś czas stan.json, gdy nie trwa budowa (wtedy nikt inny go nie odświeża)."""

    def __init__(self, base, odswiez_stan=None, log=None):
        self.base = base
        self.d = {'stan': 'trwa', 'budowa': None, 'plik': None, 'procent': 0, 'bytes': None, 'komunikat': '', 'czas': iso(), 'tablet': None}
        self.t_zapis = 0.0
        self.t_stan = 0.0
        self.odswiez_stan = odswiez_stan
        self.log = log or (lambda t: None)

    def zapisz(self, stan=None, procent=None, komunikat=None, wymus=True, **kw):
        if stan is not None:
            self.d['stan'] = stan
        if procent is not None:
            self.d['procent'] = max(0, min(100, int(procent)))
        if komunikat is not None:
            self.d['komunikat'] = komunikat
            if wymus:
                self.log(komunikat)
        self.d.update(kw)
        self.d['czas'] = iso()
        t = time.time()
        if not wymus and t - self.t_zapis < ZAPIS_CO_S:
            return
        self.t_zapis = t
        pakiet.zapisz_json(os.path.join(self.base, 'wysylka.json'), self.d)
        if self.odswiez_stan and (wymus or t - self.t_stan >= STAN_CO_S):
            self.t_stan = t
            try:
                self.odswiez_stan()
            except Exception as e:  # stan.json nie może przerwać wysyłki
                self.log('nie udało się odświeżyć stan.json: %s: %s' % (type(e).__name__, e))

    def blad(self, komunikat):
        self.zapisz('blad', komunikat=komunikat)


# ---------- kopiowanie ----------
def push(adb, lokalny, zdalny, rozmiar, postep, co_ile=None, bez_postepu=None, maks=None):
    """`adb push` w osobnej grupie procesów. Postęp: procenty z wyjścia adb (gdy je pisze) i rozmiar .part na tablecie
    (stat co ~10 s, bo przez rurę adb zwykle nic nie pisze). Brak przyrostu przez BEZ_POSTEPU_S = zerwane: proces zabity, błąd."""
    co_ile = CO_ILE_S if co_ile is None else co_ile
    bez_postepu = BEZ_POSTEPU_S if bez_postepu is None else bez_postepu
    maks = MAKS_PUSH_S if maks is None else maks
    try:
        p = subprocess.Popen(adb.polecenie('push', lokalny, zdalny), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        raise BladTabletu('nie można uruchomić adb push: %s' % e)
    stan = {'proc': None, 'ogon': []}

    def czytaj():
        bufor = b''
        while True:
            b = p.stdout.read1(65536) if hasattr(p.stdout, 'read1') else p.stdout.read(4096)
            if not b:
                break
            bufor += b
            czesci = re.split(rb'[\r\n]', bufor)
            bufor = czesci.pop()
            for c in czesci:
                t = c.decode('utf-8', 'replace').strip()
                if not t:
                    continue
                m = POSTEP_RE.search(t)
                if m:
                    stan['proc'] = min(100, int(m.group(1)))
                else:
                    stan['ogon'] = (stan['ogon'] + [t])[-10:]
        t = bufor.decode('utf-8', 'replace').strip()
        if t:
            m = POSTEP_RE.search(t)
            if m:
                stan['proc'] = min(100, int(m.group(1)))
            else:
                stan['ogon'] = (stan['ogon'] + [t])[-10:]
    watek = threading.Thread(target=czytaj, daemon=True)
    watek.start()
    t0 = t_ruch = time.time()
    t_stat = 0.0
    ost_rozm, ost_proc = -1, None
    try:
        while p.poll() is None:
            try:
                p.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                pass
            if p.poll() is not None:
                break
            teraz = time.time()
            if teraz - t_stat >= co_ile:
                t_stat = teraz
                try:
                    r = rozmiar_zdalny(adb, zdalny)
                except BladTabletu:
                    r = None
                if r is not None and r != ost_rozm:
                    ost_rozm, t_ruch = r, teraz
                if stan['proc'] != ost_proc:
                    ost_proc, t_ruch = stan['proc'], teraz
                pr = max(stan['proc'] or 0, int(100 * ost_rozm / rozmiar) if rozmiar and ost_rozm > 0 else 0)
                postep(min(99, pr), max(ost_rozm, 0))
            if teraz - t_ruch > bez_postepu:
                _killpg(p)
                raise BladTabletu('kopiowanie na tablet stoi od %d min (kabel, Wi-Fi albo tablet uśpiony?): przerwane; wyślij ponownie'
                                  % (bez_postepu // 60))
            if teraz - t0 > maks:
                _killpg(p)
                raise BladTabletu('kopiowanie trwa dłużej niż %d h: przerwane' % (maks // 3600))
    except BaseException:
        _killpg(p)
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            _killpg(p, signal.SIGKILL)
        raise
    finally:
        watek.join(timeout=5)
        try:
            p.stdout.close()
        except OSError:
            pass
    if p.returncode != 0:
        raise BladTabletu('adb push przerwane (kod %d): %s' % (p.returncode, ' / '.join(stan['ogon'][-3:]) or 'bez komunikatu'))


# ---------- polecenie send ----------
def wyslij(base, serial=None, log=print, odswiez_stan=None, params=None):
    import silnik  # tu, nie na górze: silnik importuje ten moduł przy składaniu stan.json
    base = os.path.abspath(base)
    os.makedirs(base, exist_ok=True)
    blok = Blokada(os.path.join(base, '.wysylka.lock'))
    if not blok.zajmij({'pid': os.getpid(), 'start': iso()}):
        log('wysyłka już trwa')
        return KOD_ZAJETE
    Z = Zapis(base, odswiez_stan, log)
    stare = {}

    def sygnal(signum, frame):
        raise Przerwano()
    if threading.current_thread() is threading.main_thread():
        for s in (signal.SIGTERM, signal.SIGINT):
            stare[s] = signal.signal(s, sygnal)
    adb = None
    part = None
    try:
        P = params if params is not None else silnik.wczytaj_params(base)
        bz = silnik.biezaca(base)
        if not isinstance(bz, dict) or not bz.get('id') or not bz.get('paczka'):
            Z.blad('brak zwalidowanej i podpisanej paczki (biezaca.json): najpierw zbuduj i podpisz mapę')
            return KOD_BLAD
        cel, part = sciezki_na_tablecie(bz['id'])
        blok.opisz({'pid': os.getpid(), 'budowa': bz['id'], 'start': iso()})
        Z.zapisz('trwa', 0, 'sprawdzam podpis paczki %s' % bz['id'], budowa=bz['id'], plik=cel, tablet=None)
        pd = os.path.dirname(bz['paczka'])
        e = pakiet.sprawdz_podpisana(pd, P.get('key') or '')
        rel = pakiet.wczytaj_json(os.path.join(pd, pakiet.RAPORT_PODPISU)) or {}
        if e:
            raise BladTabletu('paczka %s nie jest podpisana albo nie przechodzi kontroli (%s): najpierw „Podpisz paczkę”' % (bz['id'], e))
        if rel.get('files_sha256') != bz.get('files_sha256'):
            raise BladTabletu('podpisana paczka ma inne files_sha256 niż zwalidowana (biezaca.json): nie wysyłam')
        lokalny = os.path.join(pd, rel.get('archive') or pakiet.NAZWA_PACZKI)
        rozmiar = os.path.getsize(lokalny)
        sha = rel.get('archive_sha256')   # sprawdz_podpisana policzyła sumę pliku i porównała z raportem
        Z.zapisz(bytes=rozmiar)
        exe = znajdz_adb(P)
        if not exe:
            raise BladTabletu('brak programu adb na Macu: zainstaluj go w Terminalu poleceniem „brew install android-platform-tools” '
                              '(albo wpisz ścieżkę w params.json jako adb)')
        Z.zapisz('trwa', 0, 'szukam tabletu (adb devices)')
        kod, out = Adb(exe).run(['devices', '-l'])
        if kod != 0:
            raise BladTabletu('adb devices nie działa (kod %d): %s' % (kod, out.strip()[-200:]))
        u = wybierz_tablet(parsuj_urzadzenia(out), serial or P.get('tablet_serial'))
        adb = Adb(exe, u['serial'])
        Z.zapisz(tablet=opis_tabletu(u))
        jest = rozmiar_zdalny(adb, cel)
        if jest == rozmiar:
            Z.zapisz('trwa', 0, 'na tablecie jest już plik tej budowy: liczę jego sumę SHA-256 (1–2 min)')
            if sha_zdalne(adb, cel) == sha:
                Z.zapisz('wyslano', 100, 'paczka już jest na tablecie (%s, suma SHA-256 zgodna): nie kopiuję drugi raz' % cel)
                return KOD_OK
            log('plik na tablecie ma inną sumę: usuwam go i wysyłam od nowa')
            usun_zly_cel(adb, cel)
        part_jest = rozmiar_zdalny(adb, part) or 0
        wolne = wolne_miejsce(adb)
        if wolne is None:
            raise BladTabletu('nie udało się odczytać wolnego miejsca w %s na tablecie (df/stat): nie wysyłam w ciemno' % KATALOG_TABLETU)
        potrzeba = rozmiar + ZAPAS_B - part_jest
        if wolne < potrzeba:
            raise BladTabletu('za mało miejsca na tablecie: wolne %s, potrzeba %s (paczka %s + 1 GB zapasu); usuń stare paczki map '
                              'z Download na tablecie' % (gb(wolne), gb(potrzeba), gb(rozmiar)))
        Z.zapisz('trwa', 0, 'kopiuję %s na tablet %s' % (gb(rozmiar), opis_tabletu(u)))

        def postep(proc, bajty):
            Z.zapisz('trwa', proc, 'kopiuję na tablet: %s z %s' % (gb(bajty), gb(rozmiar)) if bajty else 'kopiuję na tablet (%d%%)' % proc,
                     wymus=False)
        try:
            push(adb, lokalny, part, rozmiar, postep)
        except BladTabletu:
            usun_part(adb, part)      # niedokończony .part zajmuje miejsce na tablecie; to nasz plik
            raise
        po = rozmiar_zdalny(adb, part)
        if po != rozmiar:
            usun_part(adb, part)
            raise BladTabletu('po kopiowaniu plik na tablecie ma %s B zamiast %d B: plik .part usunięty, wyślij ponownie' % (po, rozmiar))
        Z.zapisz('trwa', 99, 'liczę sumę SHA-256 na tablecie (1–2 min)')
        s = sha_zdalne(adb, part)
        if s != sha:
            usun_part(adb, part)
            raise BladTabletu('suma SHA-256 na tablecie (%s…) inna niż paczki (%s…): plik .part usunięty; sprawdź kabel i wyślij ponownie'
                              % (s[:12], str(sha)[:12]))
        kod, out = adb.shell('mv %s %s' % (q(part), q(cel)))
        if rozmiar_zdalny(adb, cel) != rozmiar:
            raise BladTabletu('nie udało się zmienić nazwy %s na %s (kod %d): %s' % (part, cel, kod, out.strip()[-200:]))
        Z.zapisz('wyslano', 100, 'wysłano na tablet %s i sprawdzono sumę SHA-256: %s' % (opis_tabletu(u), cel))
        return KOD_OK
    except BladTabletu as e:
        Z.blad(str(e))
        return e.kod
    except Przerwano:
        if adb is not None and part:
            usun_part(adb, part)
        Z.blad('wysyłka przerwana (proces zatrzymany); wyślij ponownie')
        return KOD_BLAD
    except Exception as e:  # noqa: BLE001 - wynik zawsze trafia do wysylka.json
        Z.blad('nieoczekiwany błąd wysyłki %s: %s' % (type(e).__name__, e))
        raise
    finally:
        for s, h in stare.items():
            signal.signal(s, h)
        blok.zwolnij()
