#!/usr/bin/env python3
"""mapgen 2: „Zbuduj mapę od zera” = jeden przebieg od świeżych danych do zwalidowanej paczki czekającej na podpis.
Kontrakt: KONTRAKT.md (obok). Python 3.9+, tylko biblioteka standardowa + osmium, tippecanoe, openssl, overturemaps.

  build --new                  nowa budowa, wszystkie etapy        kod 0 = zwalidowana, 2 = błąd etapu, 3 = zatrzymana, 4 = zajęte
  build --resume [ID]          wznowienie ostatniej (albo wskazanej) niezakończonej budowy
  stop                         prosi trwającą budowę o zatrzymanie (STOP + SIGTERM do grupy procesów etapu)
  sign [--passin-stdin]        podpis paczki z biezaca.json (nic nie podmienia); 5 = złe hasło
  status                       wypisuje stan.json
  list                         lista budów (JSON): id, stan, rozmiar, źródła, bieżąca, podpisana
  send [--serial S]            podpisana bieżąca paczka na tablet przez adb: 0 = wysłano (suma zgodna), 2 = błąd, 4 = wysyłka trwa,
                               6 = brak tabletu albo kilka urządzeń bez numeru
  remove ID                    usuwa katalog budowy (nie bieżącej, nie trwającej, nie wysyłanej): 0, 2 = odmowa
  clean [--na-sucho]           sprząta BASE/zasoby (stare PBF, wydania Overture, *.part); JSON {usuniete, zwolniono_bytes}
  publish-check [--tryb integracja|publikacja]   0 = wolno, 3 = nie wolno
  attest ID STAN [--note T] [--raport R]       ręczne potwierdzenie bramki binaria/konsument/odbior

Miejsca: BASE = ~/apex-map-mac (zmienna MAPGEN_BASE). Konfiguracja: BASE/mapgen/params.json.
Nic nie publikuje, nic nie instaluje na tablecie (send kopiuje jeden plik do Download), nie rusza CT100. Hasło klucza: tylko stdin (--passin-stdin) albo pytanie openssl."""
import sys

sys.dont_write_bytecode = True  # kod nie pisze do własnego katalogu

import argparse  # noqa: E402
import fcntl  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import pakiet  # noqa: E402
import porzadki  # noqa: E402
import silnik  # noqa: E402
import tablet  # noqa: E402


def _odswiez_stan(base):
    """Gdy żadna budowa nie trwa, stan.json składamy od nowa z plików (budowa zapisuje go sama)."""
    if silnik.kto_buduje(base) is None:
        return silnik.zapisz_stan(base, None, trwa=False)
    return None


def cmd_build(a, base, etapy_pakiet):
    S = silnik.Silnik(base=base, etapy_pakiet=etapy_pakiet)
    if a.new:
        return S.buduj(nowa=True)
    return S.buduj(nowa=False, id_=a.resume or None)


def cmd_stop(a, base):
    print(silnik.zatrzymaj(base))
    return 0


def cmd_status(a, base):
    d = _odswiez_stan(base)
    if d is None:
        d = silnik.jl(os.path.join(base, 'stan.json'), {}) or {}
    print(json.dumps(d, ensure_ascii=False, indent=1))
    return 0


def cmd_list(a, base):
    rozm = porzadki.rozmiary(base)
    out = []
    for b in porzadki.opisy_budow(base, rozm, maks=None):
        # pola sprzed etapu 2 bez zmiany znaczenia (kontrakt p. 2): rozmiar, stan = stan z budowa.json; stan jak w stan.json obok
        b['rozmiar'] = b.get('bytes')
        b['stan_stacji'] = b['stan']
        b['stan'] = (silnik.jl(os.path.join(b['katalog'], 'budowa.json'), {}) or {}).get('stan')
        out.append(b)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


def cmd_send(a, base):
    def odswiez():
        if silnik.kto_buduje(base) is None:
            silnik.zapisz_stan(base, None, trwa=False)
    kod = tablet.wyslij(base, serial=a.serial or None, log=lambda t: print(t, flush=True), odswiez_stan=odswiez)
    try:
        _odswiez_stan(base)
    except Exception as e:  # noqa: BLE001 - wynik wysyłki jest już w wysylka.json
        print('stan.json: %s: %s' % (type(e).__name__, e))
    return kod


def cmd_remove(a, base):
    kod, kom, _ = porzadki.usun_budowe(base, a.id)
    print(kom)
    _odswiez_stan(base)
    return kod


def cmd_clean(a, base):
    kod, w = porzadki.sprzataj(base, na_sucho=a.na_sucho)
    if w.get('blad'):
        print(w['blad'])
        return kod
    print(porzadki.wynik_json(w))
    if not a.na_sucho:
        _odswiez_stan(base)
    return kod


def cmd_sign(a, base):
    P = silnik.wczytaj_params(base)
    os.makedirs(base, exist_ok=True)
    fd = os.open(os.path.join(base, '.podpis.lock'), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print('podpis już trwa (inne wywołanie sign)')
            return 2
        bz = silnik.biezaca(base)
        if not bz or not bz.get('paczka') or not bz.get('files_sha256'):
            print('brak zwalidowanej paczki (biezaca.json): najpierw build')
            return 2
        pd = os.path.dirname(bz['paczka'])
        rel = silnik.jl(os.path.join(pd, pakiet.RAPORT_PODPISU))
        if rel:
            e = pakiet.sprawdz_podpisana(pd, P.get('key') or '')
            if e is None and rel.get('files_sha256') == bz.get('files_sha256'):
                print('paczka %s jest już podpisana i zweryfikowana; nic nie robię' % bz.get('id'))
                _po_podpisie(base, P)
                return 0
            print('ODMOWA: paczka ma raport podpisu, ale nie przechodzi kontroli: %s' % (e or 'files_sha256 inny niż w biezaca.json'))
            return 2
        haslo = sys.stdin.readline() if a.passin_stdin else None
        try:
            rep = pakiet.podpisz(pd, P.get('key'), bz['files_sha256'], P.get('approval_id'), bool(P.get('integration_only', True)),
                                 zrodla=bz.get('zrodla') or {}, haslo=haslo, archive_sha256_oczekiwany=bz.get('sha256'), log=print)
        except pakiet.BladPakietu as e:
            print(str(e))
            return e.kod
        finally:
            haslo = None
        d = _po_podpisie(base, P)
        print(json.dumps((d or {}).get('paczka') or rep, ensure_ascii=False, indent=1))
        return 0
    finally:
        os.close(fd)


def _po_podpisie(base, P):
    try:
        silnik.pub_check(base, 'integracja' if P.get('integration_only', True) else 'publikacja', P)
    except Exception as e:
        print('bramka publikacji: %s: %s' % (type(e).__name__, e))
    return _odswiez_stan(base)


def cmd_publish_check(a, base):
    g = silnik.pub_check(base, a.tryb)
    _odswiez_stan(base)
    print(json.dumps(g, ensure_ascii=False, indent=1))
    return 0 if g['dozwolone'] else 3


def cmd_attest(a, base):
    p = os.path.join(base, 'mapgen', 'attest.json')
    att = silnik.jl(p, {}) or {}
    att[a.id] = {'stan': a.stan, 'note': a.note, 'raport': a.raport, 'czas': silnik.iso()}
    silnik.jw(p, att)
    _odswiez_stan(base)
    print('zapisano', a.id, a.stan)
    return 0


def parser():
    p = argparse.ArgumentParser(prog='mapgen.py', description='mapgen 2: budowa mapy GRAPH2 na Macu (KONTRAKT.md)')
    s = p.add_subparsers(dest='c', required=True)
    b = s.add_parser('build', help='budowa: --new albo --resume [ID]')
    g = b.add_mutually_exclusive_group(required=True)
    g.add_argument('--new', action='store_true', help='nowy katalog budowy, wszystkie etapy na świeżych danych')
    g.add_argument('--resume', nargs='?', const='', metavar='ID', help='wznów ostatnią (albo wskazaną) niezakończoną budowę')
    s.add_parser('stop', help='zatrzymaj trwającą budowę')
    sg = s.add_parser('sign', help='podpisz paczkę z biezaca.json')
    sg.add_argument('--passin-stdin', action='store_true', help='hasło klucza z pierwszej linii stdin (nigdzie nie zapisywane)')
    s.add_parser('status', help='wypisz stan.json')
    s.add_parser('list', help='lista budów (JSON)')
    se = s.add_parser('send', help='wyślij podpisaną bieżącą paczkę na tablet (adb)')
    se.add_argument('--serial', help='numer urządzenia z „adb devices” (gdy podłączonych jest kilka)')
    r = s.add_parser('remove', help='usuń katalog budowy (nie bieżącej, nie trwającej)')
    r.add_argument('id', metavar='ID')
    c = s.add_parser('clean', help='posprzątaj BASE/zasoby (stare PBF, wydania Overture, *.part)')
    c.add_argument('--na-sucho', action='store_true', help='tylko policz, nic nie usuwaj')
    q = s.add_parser('publish-check', help='bramka publikacji: 0 = wolno, 3 = nie wolno')
    q.add_argument('--tryb', default='integracja', choices=['integracja', 'publikacja'])
    t = s.add_parser('attest', help='ręczne potwierdzenie bramki')
    t.add_argument('id', choices=['binaria', 'konsument', 'odbior'])
    t.add_argument('stan', choices=['ok', 'blad', 'nie_wykonano'])
    t.add_argument('--note')
    t.add_argument('--raport')
    return p


def main(argv=None, etapy_pakiet='etapy'):
    a = parser().parse_args(argv)
    base = silnik.base_dir()
    silnik.uzupelnij_path()     # launchd: bez /opt/homebrew/bin nie ma osmium, tippecanoe ani openssl z Homebrew
    if a.c == 'build':
        return cmd_build(a, base, etapy_pakiet)
    if a.c == 'stop':
        return cmd_stop(a, base)
    if a.c == 'sign':
        return cmd_sign(a, base)
    if a.c == 'status':
        return cmd_status(a, base)
    if a.c == 'list':
        return cmd_list(a, base)
    if a.c == 'publish-check':
        return cmd_publish_check(a, base)
    if a.c == 'send':
        return cmd_send(a, base)
    if a.c == 'remove':
        return cmd_remove(a, base)
    if a.c == 'clean':
        return cmd_clean(a, base)
    return cmd_attest(a, base)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as e:  # nieobsłużony błąd: pełny ślad do dziennika agenta, a na końcu jedno zdanie, które agent pokaże w Stacji
        import traceback
        traceback.print_exc()
        print('STOP [mapgen] nieoczekiwany błąd programu %s: %s' % (type(e).__name__, e), flush=True)
        sys.exit(1)
