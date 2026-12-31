"""Stacja jako serwer aplikacji Apex (Android, tablet w nawigacji): wersje APK i aktualizacje, konfiguracja
z kluczem TomTom, odbiór dziennika z tabletu. Tylko biblioteka standardowa; wpina się w serwer Stacji (stacja.py).

Kontrakt aplikacji (nagłówek X-Klucz = klucz aplikacji, brak/zły = 401):
  GET  /api/nav/apex/app/manifest.json  -> {"versionCode","versionName","bytes","sha256"} (404 gdy brak wersji)
  GET  /api/nav/apex/app/apex.apk       -> plik, Range (206/416), Content-Length, Accept-Ranges
  GET  /api/nav/apex/manifest.json      -> oferta mapy z dysku Stacji: {"sha256","bytes","unpackedBytes","region","release","built","url"} (404 gdy brak)
  GET  /api/nav/apex/map.zip            -> paczka mapy, Range (206/416), Content-Length, Accept-Ranges
  GET  /api/nav/apex/config[?z=liczniki] -> {"tomtomKey": str, "hereKey": str}  (z: liczniki korków z aplikacji)
  POST /api/nav/apex/log                -> zapis dziennika (tekst lub zip, do 5 MB)
  POST /api/nav/apex/route.ntr          -> 501 (liczenie tras online – później)
GUI (strona /apex, za PIN-em; sesja w nagłówku X-Sesja): /api/apex/...  Dostęp tylko z sieci prywatnej (LAN).
Klucze (TomTom, aplikacji) i PIN leżą tylko w katalogu danych Stacji (plik 0600), nigdy w repo ani w logach.
"""
from html import unescape as html_unescape
import hashlib
import hmac
import ipaddress
import json
import math
import os
import re
import secrets
import shutil
import struct
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import urllib.error
import urllib.request
import zipfile
from urllib.parse import parse_qs, urlencode, urlsplit

import dodatek_http
import tozsamosc

PAKIET = "pl.nt1100"
MAX_APK = 300 << 20
MAX_LOG = 5 << 20
MAX_DZIENNIKOW = 200
SESJA_S = 12 * 3600
PODGLAD_B = 200 * 1024
EKIPA_URL = os.environ.get("STACJA_EKIPA_URL", "http://127.0.0.1:8765")  # serwis Ekipy w tym samym kontenerze
EKIPA_BLEDY = {"taken": "To imię jest już w planerze. Dopisz coś, żeby odróżnić, na przykład pierwszą literę nazwiska.", "capacity": "Planer ma już najwięcej osób, ile się mieści.",
               "person": "Tej osoby nie ma już w planerze.", "title": "Wpisz imię, najwyżej 32 znaki."}
PLACES_URL = os.environ.get("STACJA_PLACES_URL", "https://places.googleapis.com/v1/places:searchNearby")
MAX_KOPIA = 2 << 20
KOPII = 10
KOD_WAZNY_S = 7 * 86400
RE_KLUCZ_USTAWIEN = re.compile(r"[A-Za-z0-9_.\-]{1,60}")
RE_UWAGA = re.compile(r"[0-9]{10}-[0-9a-f]{8}")

A = None  # jedyna instancja (otwiera ją main Stacji albo test)


DODATEK_NIEPOTWIERDZONY = ("Dodatek nie potwierdził, że zna ten klucz, więc klucz nie został wysłany. Sprawdź adres i klucz ekranu "
                           "(co najmniej 12 znaków), a dodatek zaktualizuj do 1.8.9 lub nowszego.")


class BladApex(Exception):
    def __init__(self, tekst, kod=400):
        super().__init__(tekst)
        self.kod = kod


# ---------------------------------------------------------------- odczyt AndroidManifest.xml z APK (binarny XML)

def _napis(dane, pool, i):
    """Łańcuch nr i z puli ciągów (UTF-8 lub UTF-16)."""
    start, n, flagi, off0 = pool
    if i < 0 or i >= n:
        return None
    off = struct.unpack_from("<I", dane, start + 28 + 4 * i)[0] + off0
    if flagi & 0x100:
        p = off
        d = dane[p]
        p += 2 if d & 0x80 else 1
        b = dane[p]
        if b & 0x80:
            b = ((b & 0x7F) << 8) | dane[p + 1]
            p += 2
        else:
            p += 1
        return dane[p:p + b].decode("utf-8", "replace")
    d = struct.unpack_from("<H", dane, off)[0]
    if d & 0x8000:
        d = ((d & 0x7FFF) << 16) | struct.unpack_from("<H", dane, off + 2)[0]
        off += 4
    else:
        off += 2
    return dane[off:off + 2 * d].decode("utf-16-le", "replace")


def czytaj_manifest(dane):
    """Z binarnego AndroidManifest.xml: {"pakiet","versionCode","versionName"} (brakujące = None)."""
    if len(dane) < 16 or struct.unpack_from("<H", dane, 0)[0] != 0x0003:
        raise ValueError("to nie jest binarny AndroidManifest.xml")
    pool = None
    p = struct.unpack_from("<H", dane, 2)[0]
    while p + 8 <= len(dane):
        typ, hdr, rozm = struct.unpack_from("<HHI", dane, p)
        if rozm < 8 or p + rozm > len(dane):
            break
        if typ == 0x0001:
            n, _, flagi, s0 = struct.unpack_from("<IIII", dane, p + 8)
            pool = (p, n, flagi, p + s0)
        elif typ == 0x0102 and pool:
            nazwa = struct.unpack_from("<I", dane, p + 20)[0]
            atr_od, atr_rozm, atr_n = struct.unpack_from("<HHH", dane, p + 24)
            if _napis(dane, pool, nazwa) != "manifest":
                raise ValueError("pierwszy element to nie <manifest>")
            out = {"pakiet": None, "versionCode": None, "versionName": None}
            for k in range(atr_n):
                a = p + 16 + atr_od + k * (atr_rozm or 20)
                _, nm, raw, _, _, typ_w, dat = struct.unpack_from("<IIIHBBI", dane, a)
                nm = _napis(dane, pool, nm)
                if nm in ("package", "versionName"):
                    idx = raw if raw != 0xFFFFFFFF else (dat if typ_w == 3 else None)
                    out["pakiet" if nm == "package" else "versionName"] = _napis(dane, pool, idx) if idx is not None else None
                elif nm == "versionCode" and typ_w in (0x10, 0x11):
                    out["versionCode"] = dat
            return out
        p += rozm
    raise ValueError("w manifeście nie ma elementu <manifest>")


def czytaj_apk(sciezka):
    """Odczyt pakietu i wersji z pliku APK. Błąd (ValueError) = to nie jest czytelny APK."""
    if not zipfile.is_zipfile(sciezka):
        raise ValueError("to nie jest plik APK (nie jest archiwum zip)")
    with zipfile.ZipFile(sciezka) as z:
        try:
            i = z.getinfo("AndroidManifest.xml")
        except KeyError:
            raise ValueError("w pliku nie ma AndroidManifest.xml – to nie jest APK")
        if i.file_size > 4 << 20:
            raise ValueError("AndroidManifest.xml podejrzanie duży")
        return czytaj_manifest(z.read(i))


# ---------------------------------------------------------------- magazyn

def _sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _bezpieczna(s, dl=40):
    return re.sub(r"[^A-Za-z0-9._-]", "_", s or "")[:dl] or "nieznana"


def _teraz():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _zapisz_bajty(p, dane, tryb=0o640):
    """Zapis atomowy i trwały: plik tymczasowy obok, fsync, podmiana. Przerwanie w dowolnej chwili zostawia stary plik w całości.
    Błąd dysku (brak miejsca, uprawnienia) = BladApex 507 i żadnej zmiany; plik tymczasowy jest sprzątany."""
    tmp = "%s.%s.tmp" % (p, secrets.token_hex(4))   # unikalna nazwa: równoległe zapisy nie kasują sobie pliku tymczasowego
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, tryb)
        with os.fdopen(fd, "wb") as f:
            f.write(dane)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except OSError as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise BladApex("Nie udało się zapisać danych na dysku Stacji (%s). Nic nie zostało zmienione." % (e.strerror or "błąd dysku"), 507)
    try:      # trwałość samej podmiany nazwy (po zaniku zasilania); brak wsparcia w systemie plików nie jest błędem
        fd = os.open(os.path.dirname(p) or ".", os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _zapisz_json(p, d, tajny=False, kopia=False):
    """kopia=True (pliki krytyczne: ustawienia, koledzy): przed podmianą ostatnia dobra wersja trafia do <plik>.bak."""
    dane = json.dumps(d, ensure_ascii=False).encode("utf-8")
    tryb = 0o600 if tajny else 0o640
    if kopia:
        try:
            with open(p, "rb") as f:
                stare = f.read()
            json.loads(stare)                      # do kopii idzie tylko czytelny plik
            _zapisz_bajty(p + ".bak", stare, tryb)
        except (OSError, ValueError):
            pass
    _zapisz_bajty(p, dane, tryb)


def _dl(h):
    """Content-Length jako liczba ≥ 0; nieliczbowy albo ujemny = błąd 400 (zamiast zerwanego połączenia)."""
    try:
        n = int(h.headers.get("Content-Length") or 0)
    except ValueError:
        raise BladApex("Zły nagłówek Content-Length.")
    if n < 0:
        raise BladApex("Zły nagłówek Content-Length.")
    return n


def _wczytaj_json(p, domyslne):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return domyslne


def _wczytaj_krytyczny(p, domyslne, typ, nazwa):
    """Plik, którego utrata zmienia zabezpieczenia (PIN i klucze, lista kolegów). Brak pliku i kopii = pierwsze uruchomienie (domyślne).
    Plik uszkodzony albo usunięty przy istniejącej kopii .bak = odtworzenie z kopii (uszkodzony zostaje obok jako .uszkodzony-<czas>).
    Uszkodzony bez dobrej kopii albo nieczytelny (uprawnienia) = BladApex 503: Stacja nie udaje pierwszego uruchomienia,
    bo wtedy każdy w sieci mógłby ustawić nowy PIN."""
    def czytaj(sc):
        with open(sc, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, typ):
            raise ValueError("zły typ")
        return d
    try:
        return czytaj(p)
    except FileNotFoundError:
        zly = None
    except ValueError:
        zly = "uszkodzony"
    except OSError as e:
        raise BladApex("Stacja nie może odczytać pliku „%s” (%s). Popraw uprawnienia katalogu danych." % (nazwa, e.strerror or "błąd dysku"), 503)
    try:
        d = czytaj(p + ".bak")
    except FileNotFoundError:
        if zly is None:
            return domyslne
        d = None
    except (OSError, ValueError):
        d = None
    if d is None:
        raise BladApex("Plik „%s” na Stacji jest uszkodzony i nie ma dobrej kopii. Dla bezpieczeństwa Stacja nie działa na pustych "
                       "ustawieniach. Przywróć go z kopii zapasowej (stacja/README.md, „Kopie i odtwarzanie”)." % nazwa, 503)
    try:
        if zly:
            os.replace(p, "%s.uszkodzony-%s" % (p, time.strftime("%Y%m%d-%H%M%S")))
        with open(p + ".bak", "rb") as f:
            _zapisz_bajty(p, f.read(), 0o600)
        print("Stacja: plik %s odtworzony z kopii .bak (%s)" % (nazwa, zly or "brak pliku"), file=sys.stderr, flush=True)
    except (OSError, BladApex):
        pass                                        # odczyt z kopii i tak się udał; naprawa pliku przy następnym zapisie
    ODTWORZONE[nazwa] = _teraz()
    return d


ODTWORZONE = {}     # nazwa pliku krytycznego -> kiedy odtworzono go z kopii (pokazuje diagnostyka)


class Apex:
    def __init__(self, katalog):
        self.kat = os.path.join(katalog, "apex")
        self.wersje = os.path.join(self.kat, "wersje")
        self.dz = os.path.join(self.kat, "dzienniki")
        self.tmp = os.path.join(self.kat, "tmp")
        self.mapa_kat = os.path.join(self.kat, "mapa")   # manifest.json + map.zip (paczka mapy podawana w sieci domowej)
        for d in (self.kat, self.wersje, self.dz, self.tmp, self.mapa_kat):
            os.makedirs(d, mode=0o750, exist_ok=True)
        try:
            os.chmod(self.kat, 0o750)
        except OSError:
            pass
        self.blokada = threading.Lock()
        self.blokada_mapy = threading.Lock()
        self.blokada_kolegow = threading.Lock()
        self.blokada_ust = threading.RLock()      # odczyt–zmiana–zapis ustawień jako jedna operacja (równoległe żądania nie gubią zmian)
        self.blokada_sesji = threading.Lock()
        self.bledne_piny = []        # znaczniki czasu błędnych PIN-ów z całej sieci (ochrona, gdy ktoś zmienia adresy IP)
        self.transfery = 0           # trwające wysyłki dużych plików (mapa, APK) i wgrywania: aktualizator czeka z restartem
        self._diag = (0, None)       # pamięć podręczna diagnostyki (czas, wynik)
        self.blokada_diag = threading.Lock()
        self._posprzataj_po_przerwaniu()
        self.bledne_kody = []     # znaczniki czasu błędnych kodów zaproszeń (ochrona przed zgadywaniem)
        self.pobieranie = {}      # stan ostatniego pobierania mapy z katalogu (pamięć)
        self.powiaty_blad = ""
        self.sesje = {}        # token -> wygasa
        self.proby = {}        # ip -> (liczba błędów, do kiedy zablokowane)
        self.kontakt = _wczytaj_json(os.path.join(self.kat, "kontakt.json"), None)

    def _posprzataj_po_przerwaniu(self):
        """Start po zabitym procesie albo zaniku zasilania: niedokończone pobieranie mapy i pliki tymczasowe nie zalegają na dysku,
        a podmiana mapy przerwana między plikiem a manifestem jest kończona (inaczej Stacja przestałaby podawać dobrą mapę)."""
        nowy, man, zip_ = (os.path.join(self.mapa_kat, x) for x in ("manifest.json.nowy", "manifest.json", "map.zip"))
        try:
            m = _wczytaj_json(nowy, None)
            if isinstance(m, dict) and m.get("bytes") == os.path.getsize(zip_):
                os.replace(nowy, man)
            elif os.path.exists(nowy):
                os.remove(nowy)
        except OSError:
            pass
        for kat, wzor in ((self.mapa_kat, r".*\.pobieranie|.*\.tmp"), (self.tmp, r".*"), (self.kat, r".*\.tmp")):
            try:
                for n in os.listdir(kat):
                    sc = os.path.join(kat, n)
                    if re.fullmatch(wzor, n) and os.path.isfile(sc):
                        os.remove(sc)
            except OSError:
                pass

    def zajete(self):
        """Co Stacja właśnie robi, czego restart by nie dokończył (None = nic). Trafia do /api/stan jako „zadanie”: aktualizator czeka."""
        if self.blokada_mapy.locked():
            return "pobieranie mapy z katalogu"
        if self.transfery > 0:
            return "wysyłanie albo odbieranie dużego pliku (%d)" % self.transfery
        return None

    def _transfer(self, ile):
        with self.blokada_sesji:
            self.transfery = max(0, self.transfery + ile)

    # ---- ustawienia (sekrety)
    def ust(self):
        return _wczytaj_krytyczny(os.path.join(self.kat, "ustawienia.json"), {}, dict, "ustawienia.json")

    def zapisz_ust(self, u):
        _zapisz_json(os.path.join(self.kat, "ustawienia.json"), u, tajny=True, kopia=True)

    def mapa_oferta(self):
        """Oferta mapy z dysku (manifest.json obok map.zip); None, gdy brak albo plik nie zgadza się z opisem."""
        m = _wczytaj_json(os.path.join(self.mapa_kat, "manifest.json"), None)
        zip_ = os.path.join(self.mapa_kat, "map.zip")
        try:
            rozm = os.path.getsize(zip_)
        except OSError:
            return None
        if (not isinstance(m, dict) or m.get("bytes") != rozm or not isinstance(m.get("sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", m["sha256"])):
            return None
        o = {x: m[x] for x in ("sha256", "bytes", "unpackedBytes", "region", "release", "built") if x in m}
        o["url"] = "/api/nav/apex/map.zip"
        return o

    def klucz_app(self):
        return self.ust().get("kluczApp") or ""

    # ---- koledzy: osobny klucz do map na osobę (tylko pobieranie map przez publiczny adres, bez dostępu do reszty Stacji)
    def _koledzy_plik(self):
        return os.path.join(self.kat, "koledzy.json")

    def _koledzy_czytaj(self):
        return _wczytaj_krytyczny(self._koledzy_plik(), [], list, "koledzy.json")

    def koledzy(self):
        """Lista dla strony: bez skrótów kluczy i kodów. stan: oczekuje (kod jeszcze nie użyty), aktywny, wygasł, odwołany."""
        teraz = time.time()
        with self.blokada_kolegow:
            out = []
            for k in self._koledzy_czytaj():
                if k.get("odwolany"):
                    stan = "odwołany"
                elif k.get("hash"):
                    stan = "aktywny"
                elif float(k.get("kod_do") or 0) < teraz:
                    stan = "wygasł"
                else:
                    stan = "oczekuje"
                o = {x: k.get(x) for x in ("id", "imie", "utworzony", "ostatnio", "bajtow", "pobran", "odwolany")}
                o["stan"] = stan
                # klucz do tras online: „osobny” (od 1.4.16, tylko liczy), „wspólny” (stary: dostał wspólny klucz ekranu, trzeba go zmienić),
                # „oczekuje” (odwołanie jeszcze nie dotarło do dodatku), „-” (nie wydano / odwołany)
                if k.get("dodatek_odwolanie_oczekuje"):
                    o["trasy"] = "oczekuje"
                elif k.get("dodatek"):
                    o["trasy"] = "osobny"
                elif k.get("hash") and not k.get("odwolany") and not k.get("dodatek_odwolany"):
                    o["trasy"] = "wspólny"
                else:
                    o["trasy"] = "-"
                out.append(o)
            return out

    def kolega_dodaj(self, imie):
        """Nowy kolega: krótki kod zaproszenia (7 dni, jedno użycie). Klucz do map powstaje dopiero przy użyciu kodu w aplikacji."""
        imie = re.sub(r"\s+", " ", str(imie or "")).strip()
        if not 1 <= len(imie) <= 40 or re.search(r"[\x00-\x1f<>]", imie):
            raise BladApex("Imię: 1–40 znaków, bez znaków sterujących.")
        znaki = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"        # bez 0/O, 1/I/L (kod przepisywany z wiadomości)
        kod = "".join(secrets.choice(znaki) for _ in range(8))
        with self.blokada_kolegow:
            lista = self._koledzy_czytaj()
            if sum(1 for k in lista if not k.get("odwolany")) >= 50:
                raise BladApex("Za dużo aktywnych kolegów (50). Odwołaj kogoś.")
            kid = secrets.token_hex(4)
            lista.append({"id": kid, "imie": imie, "kod_hash": hashlib.sha256(kod.encode()).hexdigest(), "kod_do": time.time() + KOD_WAZNY_S,
                          "hash": "", "utworzony": _teraz(), "ostatnio": "", "bajtow": 0, "pobran": 0, "odwolany": False})
            _zapisz_json(self._koledzy_plik(), lista, tajny=True, kopia=True)
        return kid, kod[:4] + "-" + kod[4:]

    def kolega_wymien_kod(self, kod):
        """Kod zaproszenia -> {"m", "mk", "a", "ak", "aa"} dla aplikacji (raz). Za wiele błędów w krótkim czasie = BladApex 429."""
        teraz = time.time()
        kod = re.sub(r"[\s-]", "", str(kod or "")).upper()
        with self.blokada_kolegow:
            self.bledne_kody = [t for t in self.bledne_kody if teraz - t < 600]
            if len(self.bledne_kody) >= 10:
                raise BladApex("Za dużo błędnych kodów. Spróbuj za kilka minut.", 429)
            h = hashlib.sha256(kod.encode()).hexdigest()
            lista = self._koledzy_czytaj()
            for k in lista:
                if k.get("kod_hash") and hmac.compare_digest(k["kod_hash"], h) and not k.get("hash") and not k.get("odwolany") \
                        and float(k.get("kod_do") or 0) >= teraz:
                    u = self.ust()
                    klucz = secrets.token_urlsafe(24)
                    o = {"mk": klucz, "m": u.get("mapyUrlZew") or ""}
                    if u.get("dodatekUrlZew") and u.get("dodatekKlucz") and u.get("dodatekUrl"):
                        # 1.4.16: OSOBNY klucz do tras online dla tego kolegi (nie wspólny klucz ekranu): rejestrujemy jego skrót w dodatku,
                        # a dodatek dla takiego klucza tylko liczy trasy. Gdy dodatek nie odpowiada, kod NIE jest zużyty.
                        ak = secrets.token_urlsafe(24)
                        self.dodatek_wywolaj("/api/nav/kolega-dodaj", {"id": k["id"], "hash": hashlib.sha256(ak.encode()).hexdigest(),
                                                                       "imie": k.get("imie") or ""})
                        k["dodatek"] = True
                        o["aa"], o["ak"] = u["dodatekUrlZew"], ak
                    k["hash"] = hashlib.sha256(klucz.encode()).hexdigest()
                    k["kod_hash"] = ""
                    k["ostatnio"] = _teraz()
                    _zapisz_json(self._koledzy_plik(), lista, tajny=True, kopia=True)
                    return o
            self.bledne_kody.append(teraz)
        raise BladApex("Zły, zużyty albo wygasły kod.", 403)

    def dodatek_wywolaj(self, sciezka, cialo):
        """POST do dodatku w sieci domowej (dodatekUrl) kluczem ekranu: zarządzanie kluczami kolegów. BladApex 503, gdy dodatek nie odpowiada."""
        u = self.ust()
        adres, klucz = (u.get("dodatekUrl") or "").rstrip("/"), u.get("dodatekKlucz") or ""
        if not adres or not klucz:
            raise BladApex("Adres i klucz dodatku nie są ustawione w sekcji Klucze.", 409)
        try:
            kod, b = dodatek_http.zapytaj(adres, sciezka, klucz, 10, cialo)
            if kod == 404 and sciezka.endswith("odwolaj"):
                return {"ok": True}                        # dodatek nie zna tego klucza: i tak nie działa
            if not 200 <= kod < 300:
                raise BladApex("Dodatek odrzucił polecenie (HTTP %d)." % kod, 503)
            return json.loads(b or b"{}")
        except dodatek_http.Niepotwierdzony:
            raise BladApex(DODATEK_NIEPOTWIERDZONY, 503)
        except (OSError, ValueError):
            raise BladApex("Dodatek nie odpowiada (spróbuj za chwilę).", 503)

    def kolega_odwolaj(self, kid):
        """Odwołuje kolegę w Stacji (klucz do map) i w dodatku (klucz do tras). Gdy dodatek nie odpowiada, odwołanie w nim zostaje
        w kolejce (ponawia pętla co 30 min) i zwraca się ostrzeżenie. Zwraca (imię, ostrzeżenie albo "")."""
        with self.blokada_kolegow:
            lista = self._koledzy_czytaj()
            for k in lista:
                if k.get("id") == kid:
                    k["odwolany"] = True
                    k["kod_hash"] = ""
                    ostrz = ""
                    if k.get("dodatek"):
                        try:
                            self.dodatek_wywolaj("/api/nav/kolega-odwolaj", {"id": kid})
                            k["dodatek"] = False
                            k["dodatek_odwolany"] = True
                        except BladApex as e:
                            k["dodatek_odwolanie_oczekuje"] = True
                            ostrz = "Odwołano w Stacji, ale dodatek jeszcze działa dla tego klucza do tras: %s Ponowię sam; sprawdź stan na liście." % e
                    _zapisz_json(self._koledzy_plik(), lista, tajny=True, kopia=True)
                    return (k.get("imie") or ""), ostrz
        raise BladApex("Nie ma takiego kolegi.", 404)

    def petla_kolegow(self, odstep=60):
        """Co minutę ponawia odwołania kluczy do tras, które nie dotarły do dodatku (odwołanie ma zadziałać szybko)."""
        while True:
            time.sleep(odstep)
            try:
                self.koledzy_ponow_odwolania()
            except Exception:       # noqa: BLE001 – pętla ma żyć
                pass

    def koledzy_ponow_odwolania(self):
        """Odwołania, które nie dotarły do dodatku (jedna próba dla każdego)."""
        with self.blokada_kolegow:
            lista = self._koledzy_czytaj()
            zmiana = False
            for k in lista:
                if k.get("dodatek_odwolanie_oczekuje"):
                    try:
                        self.dodatek_wywolaj("/api/nav/kolega-odwolaj", {"id": k["id"]})
                    except BladApex:
                        continue
                    k["dodatek_odwolanie_oczekuje"] = False
                    k["dodatek"] = False
                    k["dodatek_odwolany"] = True
                    zmiana = True
            if zmiana:
                _zapisz_json(self._koledzy_plik(), lista, tajny=True, kopia=True)

    def kolega_znajdz(self, klucz):
        """Id aktywnego kolegi o tym kluczu (porównanie stałoczasowe po skrócie) albo None."""
        if not klucz or len(klucz) > 200:
            return None
        h = hashlib.sha256(klucz.encode()).hexdigest()
        znaleziony = None
        with self.blokada_kolegow:
            for k in self._koledzy_czytaj():
                if hmac.compare_digest(str(k.get("hash") or ""), h) and not k.get("odwolany"):
                    znaleziony = k.get("id")
        return znaleziony

    def kolega_odnotuj(self, kid, bajty, pobranie):
        with self.blokada_kolegow:
            lista = self._koledzy_czytaj()
            for k in lista:
                if k.get("id") == kid:
                    k["ostatnio"] = _teraz()
                    k["bajtow"] = int(k.get("bajtow") or 0) + int(bajty)
                    if pobranie:
                        k["pobran"] = int(k.get("pobran") or 0) + 1
                    _zapisz_json(self._koledzy_plik(), lista, tajny=True, kopia=True)
                    return

    # ---- PIN i sesje
    @staticmethod
    def _hash_pin(pin, sol):
        return hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(sol), 200_000).hex()

    def pin_ustawiony(self):
        return bool(self.ust().get("pin"))

    def ustaw_pin(self, pin, stary=None, sesja=None):
        """Pierwsze ustawienie (stary=None) albo zmiana: zmiana wymaga dotychczasowego PIN-u i unieważnia pozostałe sesje."""
        if not re.fullmatch(r"\d{4,12}", pin or ""):
            raise BladApex("PIN to 4–12 cyfr.")
        with self.blokada_ust:
            u = self.ust()
            p = u.get("pin")
            if p and stary in (None, ""):
                raise BladApex("Podaj dotychczasowy PIN, żeby go zmienić.", 403)
            if p:
                teraz = time.time()
                with self.blokada_sesji:      # zgadywanie starego PIN-u liczy się do tego samego limitu co błędne logowania
                    self.bledne_piny = [t for t in self.bledne_piny if teraz - t < self.PROBY_OKNO_S]
                    if len(self.bledne_piny) >= self.PROBY_W_OKNIE:
                        raise BladApex("Za dużo błędnych prób PIN-u. Spróbuj za kilka minut.", 429)
                    if not hmac.compare_digest(self._hash_pin(str(stary), p["sol"]), p["hash"]):
                        self.bledne_piny.append(teraz)
                        raise BladApex("Dotychczasowy PIN się nie zgadza. PIN nie został zmieniony.", 403)
            sol = secrets.token_hex(16)
            u["pin"] = {"sol": sol, "hash": self._hash_pin(pin, sol)}
            self.zapisz_ust(u)
        with self.blokada_sesji:
            self.sesje = {k: v for k, v in self.sesje.items() if k == sesja}

    PROBY_OKNO_S = 600        # okno liczenia błędnych PIN-ów z całej sieci
    PROBY_W_OKNIE = 20        # tyle błędów w oknie wstrzymuje logowanie wszystkim (do wyjścia najstarszego błędu z okna)
    MAX_SESJI = 20

    def zaloguj(self, pin, ip):
        teraz = time.time()
        with self.blokada_sesji:       # jedna próba naraz: równoległe zgadywanie nie omija liczników ani nie zajmuje procesora
            b, do = self.proby.get(ip, (0, 0))
            if do > teraz:
                raise BladApex("Za dużo błędnych prób – poczekaj %d s." % (do - teraz + 1), 429)
            self.bledne_piny = [t for t in self.bledne_piny if teraz - t < self.PROBY_OKNO_S]
            if len(self.bledne_piny) >= self.PROBY_W_OKNIE:
                raise BladApex("Za dużo błędnych prób w sieci – logowanie wstrzymane na %d s." % (self.bledne_piny[0] + self.PROBY_OKNO_S - teraz + 1), 429)
            p = self.ust().get("pin")
            if not p or not hmac.compare_digest(self._hash_pin(str(pin or "")[:64], p["sol"]), p["hash"]):
                b += 1
                self.proby[ip] = (b, teraz + min(300, 5 * 2 ** (b - 4)) if b >= 4 else 0)
                self.bledne_piny.append(teraz)
                if len(self.proby) > 500:         # pamięć nie rośnie bez końca: zostają tylko trwające blokady
                    self.proby = {k: v for k, v in self.proby.items() if v[1] > teraz}
                raise BladApex("Zły PIN.", 401)
            self.proby.pop(ip, None)
            t = secrets.token_urlsafe(24)
            self.sesje = {k: v for k, v in self.sesje.items() if v > teraz}
            while len(self.sesje) >= self.MAX_SESJI:
                self.sesje.pop(min(self.sesje, key=self.sesje.get))
            self.sesje[t] = teraz + SESJA_S
            return t

    def wyloguj(self, h):
        with self.blokada_sesji:
            self.sesje.pop(h.headers.get("X-Sesja") or "", None)

    def sesja_ok(self, h):
        t = h.headers.get("X-Sesja") or ""
        return bool(t) and len(t) <= 100 and self.sesje.get(t, 0) > time.time()

    # ---- wersje
    def lista(self):
        out = []
        for d in os.listdir(self.wersje):
            m = _wczytaj_json(os.path.join(self.wersje, d, "meta.json"), None)
            if m and os.path.exists(os.path.join(self.wersje, d, "apex.apk")):
                out.append(m)
        out.sort(key=lambda m: m["versionCode"], reverse=True)
        return out

    def biezaca(self):
        lst = self.lista()
        if not lst:
            return None
        try:
            with open(os.path.join(self.kat, "biezaca"), encoding="utf-8") as f:
                vc = int(f.read().strip())
            for m in lst:
                if m["versionCode"] == vc:
                    return m
        except (OSError, ValueError):
            pass
        return lst[0]

    def _ustaw_biezaca(self, vc):
        _zapisz_bajty(os.path.join(self.kat, "biezaca"), str(int(vc)).encode())

    def przyjmij(self, h, vc_form, vn_form, wymus):
        """Strumieniowy odbiór pliku APK z ciała żądania, walidacja, zapis. Zwraca meta wersji."""
        n = _dl(h)
        if n <= 0:
            raise BladApex("Pusty plik.")
        if n > MAX_APK:
            raise BladApex("Plik za duży (limit %d MB)." % (MAX_APK >> 20), 413)
        tmp = os.path.join(self.tmp, "wgrywany-%s.apk" % secrets.token_hex(4))
        sha = hashlib.sha256()
        try:
            with open(tmp, "wb") as f:
                zostalo = n
                while zostalo:
                    b = h.rfile.read(min(1 << 20, zostalo))
                    if not b:
                        raise BladApex("Wgrywanie przerwane.")
                    f.write(b)
                    sha.update(b)
                    zostalo -= len(b)
            reczne = False
            try:
                m = czytaj_apk(tmp)
            except ValueError as e:
                if not (vc_form and vn_form) or not zipfile.is_zipfile(tmp):
                    raise BladApex("%s. Jeśli to na pewno APK, wpisz versionCode i versionName w formularzu." % e)
                m = {"pakiet": None, "versionCode": None, "versionName": None}
                reczne = True
            vc = m["versionCode"] if m["versionCode"] is not None else vc_form
            vn = m["versionName"] or vn_form
            if vc is None or not vn:
                raise BladApex("Nie umiem odczytać wersji z pliku – wpisz versionCode i versionName.")
            if m["pakiet"] is not None and m["pakiet"] != PAKIET:
                raise BladApex("Inny pakiet (%s) – oczekuję %s. Plik nie jest aplikacją Apex." % (m["pakiet"], PAKIET))
            if reczne and not wymus:
                raise BladApex("Wersja z formularza, bez sprawdzenia pakietu – potwierdź „wymuś”.")
            with self.blokada:
                lst = self.lista()
                naj = lst[0]["versionCode"] if lst else None
                if naj is not None and vc <= naj and not wymus:
                    raise BladApex("versionCode %d nie jest wyższy od najnowszego wgranego (%d) – aplikacja nie zaktualizuje się "
                                   "do niższej wersji. Zmień wersję w budowie albo wymuś świadomie." % (vc, naj), 409)
                d = os.path.join(self.wersje, str(vc))
                os.makedirs(d, mode=0o750, exist_ok=True)
                os.replace(tmp, os.path.join(d, "apex.apk"))
                meta = {"versionCode": vc, "versionName": vn, "bytes": n, "sha256": sha.hexdigest(),
                        "pakiet": m["pakiet"] or PAKIET, "dodano": _teraz(), "reczne": reczne}
                _zapisz_json(os.path.join(d, "meta.json"), meta)
                self._ustaw_biezaca(vc)
            return meta
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass

    def usun(self, vc, wymus):
        with self.blokada:
            lst = self.lista()
            m = next((x for x in lst if x["versionCode"] == vc), None)
            if not m:
                raise BladApex("Nie ma takiej wersji.", 404)
            biez = self.biezaca()
            if len(lst) == 1 and not wymus:
                raise BladApex("To jedyna wgrana wersja – po usunięciu tablet nie dostanie aktualizacji. Potwierdź „wymuś”.", 409)
            if biez and biez["versionCode"] == vc and not wymus:
                raise BladApex("To bieząca wersja (tablet ją pobiera). Najpierw ustaw inną jako biezącą albo potwierdź „wymuś”.", 409)
            shutil.rmtree(os.path.join(self.wersje, str(vc)))
            if biez and biez["versionCode"] == vc:
                try:
                    os.remove(os.path.join(self.kat, "biezaca"))
                except OSError:
                    pass

    def ustaw_biezaca(self, vc):
        with self.blokada:
            if not any(x["versionCode"] == vc for x in self.lista()):
                raise BladApex("Nie ma takiej wersji.", 404)
            self._ustaw_biezaca(vc)

    # ---- dzienniki z tabletu
    def zapisz_dziennik(self, h, ip):
        n = _dl(h)
        if n <= 0:
            raise BladApex("Pusty dziennik.")
        if n > MAX_LOG:
            h.close_connection = True
            raise BladApex("Dziennik za duży (limit 5 MB).", 413)
        dane = h.rfile.read(n)
        if len(dane) != n:
            raise BladApex("Dziennik urwany w trakcie wysyłania.")
        ua = h.headers.get("User-Agent") or ""
        m = re.match(r"Apex/(\S+)", ua)
        wer = _bezpieczna(m.group(1) if m else None, 20)
        rozsz = "zip" if dane[:2] == b"PK" else "txt"
        nazwa = "apex-%s-v%s.%s" % (time.strftime("%Y%m%d-%H%M%S"), wer, rozsz)
        p = os.path.join(self.dz, nazwa)
        i = 1
        while os.path.exists(p):
            i += 1
            p = os.path.join(self.dz, nazwa.replace("." + rozsz, "-%d.%s" % (i, rozsz)))
        _zapisz_bajty(p, dane)
        pliki = sorted(x for x in os.listdir(self.dz) if not x.endswith(".tmp"))
        for stary in pliki[:-MAX_DZIENNIKOW]:
            try:
                os.remove(os.path.join(self.dz, stary))
            except OSError:
                pass
        return os.path.basename(p)

    def dzienniki(self):
        out = []
        for nazwa in sorted(os.listdir(self.dz), reverse=True):
            p = os.path.join(self.dz, nazwa)
            if os.path.isfile(p):
                out.append({"plik": nazwa, "bajty": os.path.getsize(p),
                            "kiedy": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(os.path.getmtime(p)))})
        return out

    # ---- uwagi z aplikacji (serwis Ekipy, odczyt kluczem administratora)
    def ekipa(self, sciezka, dane=None):
        """POST do serwisu Ekipy z X-Admin; zwraca (typ, bajty). Błędy jako BladApex (bez ujawniania klucza)."""
        klucz = self.ust().get("ekipaAdmin") or ""
        if not klucz:
            raise BladApex("Wpisz klucz administratora Ekipy w sekcji Klucze (EKIPA_ADMIN z pliku env serwisu Ekipy).", 409)
        r = urllib.request.Request(EKIPA_URL.rstrip("/") + sciezka, data=json.dumps(dane or {}).encode(), method="POST",
                                   headers={"Content-Type": "application/json", "X-Admin": klucz})
        try:
            with urllib.request.urlopen(r, timeout=8) as f:
                return f.headers.get("Content-Type", ""), f.read(8 << 20)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise BladApex("Serwis Ekipy odrzucił klucz administratora – sprawdź EKIPA_ADMIN.", 409)
            try:
                powod = json.loads(e.read(4096)).get("error")
            except (ValueError, AttributeError, OSError):
                powod = ""
            if powod in EKIPA_BLEDY:
                raise BladApex(EKIPA_BLEDY[powod], 409)
            if sciezka.startswith("/v1/planer-") and e.code == 404:
                raise BladApex("Serwis Ekipy nie ma jeszcze planera. Najpierw trzeba go zaktualizować.", 409)
            raise BladApex("Serwis Ekipy: błąd %d." % e.code, 502)
        except (urllib.error.URLError, OSError):
            raise BladApex("Serwis Ekipy nie odpowiada (%s)." % EKIPA_URL.split("//")[-1], 502)

    # ---- planer ekipy (GR20): kto ma dostęp i linki, z których kolega ustawia swój PIN
    def planer(self, akcja, dane=None):
        adres = str(self.planer("ludzie").get("adres") or "") if akcja in ("dodaj", "link") else None
        if adres is not None and not re.fullmatch(r"https://[a-z0-9.-]+(?::[0-9]+)?", adres):
            raise BladApex("Serwis Ekipy nie zna swojego adresu z internetu (EKIPA_ADRES w jego pliku env), więc nie ma z czego zrobić linku.", 409)
        _, t = self.ekipa("/v1/planer-" + akcja, dane)
        try:
            odp = json.loads(t)
        except ValueError:
            raise BladApex("Serwis Ekipy nie ma jeszcze planera. Najpierw trzeba go zaktualizować.", 409)
        return odp if adres is None else {"id": odp["id"], "link": adres + "/planer#zapros=" + odp["kod"], "do": odp["do"]}

    def uwagi(self):
        _, t = self.ekipa("/v1/uwagi")
        stan = _wczytaj_json(os.path.join(self.kat, "uwagi_stan.json"), {})
        out = []
        for u in json.loads(t).get("uwagi", []):
            u["zalatwiona"] = stan.get(u.get("id"))
            out.append(u)
        out.sort(key=lambda u: u.get("czas") or 0, reverse=True)
        return out

    def uwaga_status(self, ident, zalatwiona):
        if not RE_UWAGA.fullmatch(ident or ""):
            raise BladApex("Zły numer uwagi.")
        with self.blokada:
            p = os.path.join(self.kat, "uwagi_stan.json")
            stan = _wczytaj_json(p, {})
            if zalatwiona:
                stan[ident] = _teraz()
            else:
                stan.pop(ident, None)
            _zapisz_json(p, stan)

    # ---- stan paczki mapy (silnik map: www/apex/manifest.json)
    def mapa(self):
        adres = (self.ust().get("mapaUrl") or "").rstrip("/")
        if not adres:
            return {"ustawiona": False}
        try:
            with urllib.request.urlopen(adres + "/apex/manifest.json", timeout=8) as f:
                m = json.loads(f.read(65536))
            return {"ustawiona": True, "ok": True, "bytes": m.get("bytes"), "sha256": m.get("sha256"), "built": m.get("built")}
        except urllib.error.HTTPError as e:
            return {"ustawiona": True, "ok": False, "blad": "brak paczki mapy (HTTP %d)" % e.code}
        except (urllib.error.URLError, OSError, ValueError):
            return {"ustawiona": True, "ok": False, "blad": "silnik map nie odpowiada"}

    # ---- dane z dodatku HA (1.4.4): adres spoza domu i klucz TomTom bez przeklejania
    def z_dodatku(self):
        """Pobiera z dodatku (adres w domu + klucz ekranu) adres spoza domu i klucz TomTom i zapisuje je.
        Zwraca, co ustawiono. Puste wartości w dodatku nie kasują tych w Stacji."""
        u = self.ust()
        adres, klucz = (u.get("dodatekUrl") or "").rstrip("/"), u.get("dodatekKlucz") or ""
        if not adres or not klucz:
            raise BladApex("Najpierw wpisz adres dodatku w domu i klucz ekranu.")
        try:
            kod, b = dodatek_http.zapytaj(adres, "/api/nav/apex-para", klucz, 8)
            if kod != 200:
                raise BladApex({401: "Dodatek: zły klucz ekranu.", 404: "Dodatek za stary (potrzebny 1.7.7, HERE od 1.7.8)."}.get(kod, "Dodatek: HTTP %d." % kod))
            d = json.loads(b)
        except dodatek_http.Niepotwierdzony:
            raise BladApex(DODATEK_NIEPOTWIERDZONY)
        except (OSError, ValueError):
            raise BladApex("Dodatek nie odpowiada pod adresem w domu.")
        with self.blokada_ust:
            return self._z_dodatku_zapisz(d)

    def _z_dodatku_zapisz(self, d):
        u = self.ust()
        wynik = {}
        zew = str(d.get("adres_spoza_domu") or "").strip().rstrip("/")
        if re.fullmatch(r"https://[A-Za-z0-9.\-]+(:\d{1,5})?", zew):
            u["dodatekUrlZew"] = wynik["dodatek_url_zew"] = zew
        t = str(d.get("tomtom_key") or "").strip()
        if t and len(t) <= 200 and not re.search(r"\s", t):
            u["tomtomKey"] = t
            wynik["tomtom"] = True
        hk = str(d.get("here_key") or "").strip()
        if hk and len(hk) <= 200 and not re.search(r"\s", hk):
            u["hereKey"] = hk
            wynik["here"] = True
        gk = str(d.get("google_key") or "").strip()
        if gk and len(gk) <= 200 and not re.search(r"\s", gk):
            u["googlePlacesKey"] = gk
            wynik["google"] = True
        self.zapisz_ust(u)
        return wynik

    # ---- zużycie korków (1.4.6): aplikacja zgłasza swoje liczniki przy /config, dodatek przez apex-para
    def zapisz_zuzycie_app(self, z):
        """Liczniki z aplikacji (TrafficUsage.wire: {"c": {"TOMTOM.INCIDENTS": "2026-11/12", ...}}). Tylko liczby i znane nazwy."""
        if not z or len(z) > 4000:
            return
        try:
            d = json.loads(z)
        except ValueError:
            return
        c = d.get("c") if isinstance(d, dict) else None
        if not isinstance(c, dict):
            return
        czyste = {}
        for k, v in list(c.items())[:20]:
            if re.fullmatch(r"(TOMTOM|HERE)\.(INCIDENTS|ROUTING|DAY)", str(k)) and re.fullmatch(r"[0-9-]{7,10}/\d{1,7}", str(v)):
                czyste[k] = v
        _zapisz_json(os.path.join(self.kat, "zuzycie-app.json"), {"ts": _teraz(), "c": czyste})

    def zuzycie_korkow(self):
        """Suma w tym miesiącu: aplikacja (ostatnio zgłoszona) + dodatek (pytany teraz, tylko LAN)."""
        miesiac = time.strftime("%Y-%m", time.gmtime())
        out = {"miesiac": miesiac, "app": {}, "dodatek": None, "app_kiedy": None}
        try:
            with open(os.path.join(self.kat, "zuzycie-app.json"), encoding="utf-8") as f:
                a = json.load(f)
            out["app_kiedy"] = a.get("ts")
            for k, v in (a.get("c") or {}).items():
                m, n = v.split("/")
                if m == miesiac:
                    out["app"][k] = int(n)
        except (OSError, ValueError, AttributeError):
            pass
        u = self.ust()
        adres, klucz = (u.get("dodatekUrl") or "").rstrip("/"), u.get("dodatekKlucz") or ""
        if adres and klucz:
            try:
                kod, b = dodatek_http.zapytaj(adres, "/api/nav/apex-para", klucz, 4)
                z = (json.loads(b).get("zuzycie") or {}) if kod == 200 else {}
                if z.get("month") == miesiac:
                    out["dodatek"] = {"tomtom": int(z.get("tomtom") or 0), "here": int(z.get("here") or 0)}
            except (OSError, ValueError, AttributeError):
                pass
        return out

    # ---- ustawienia aplikacji (trafiają do tabletu w /config)
    def ustawienia_app(self):
        return self.ust().get("ustawieniaApp") or {}

    def zapisz_ustawienia_app(self, d):
        if not isinstance(d, dict) or len(d) > 50:
            raise BladApex("Ustawienia: obiekt, najwyżej 50 pól.")
        czyste = {}
        for k, v in d.items():
            if not RE_KLUCZ_USTAWIEN.fullmatch(str(k)) or isinstance(v, (dict, list)) or len(str(v)) > 200:
                raise BladApex("Złe pole ustawień: %s (nazwa A–Z, 0–9, _.-; wartość tekst do 200 znaków)." % str(k)[:30])
            czyste[str(k)] = v if isinstance(v, (bool, int, float)) else str(v)
        with self.blokada_ust:
            u = self.ust()
            u["ustawieniaApp"] = czyste
            self.zapisz_ust(u)

    # ---- kopia tras i ulubionych z tabletu
    def zapisz_kopie(self, h):
        n = _dl(h)
        if n <= 0:
            raise BladApex("Pusta kopia.")
        if n > MAX_KOPIA:
            h.close_connection = True
            raise BladApex("Kopia za duża (limit 2 MB).", 413)
        dane = h.rfile.read(n)
        if len(dane) != n:
            raise BladApex("Kopia urwana w trakcie wysyłania.")
        try:
            tresc = json.loads(dane)
        except ValueError:
            raise BladApex("Kopia musi być poprawnym JSON-em.")
        if not isinstance(tresc, (dict, list)) or not tresc:
            raise BladApex("Pusta kopia (null albo puste {}) nie zostanie zapisana, żeby nie wyprzeć dobrych.")
        d = os.path.join(self.kat, "kopie")
        os.makedirs(d, mode=0o750, exist_ok=True)
        ts = time.strftime("%Y%m%d-%H%M%S")
        nast = max([_klucz_kopii(x)[1] for x in os.listdir(d) if _klucz_kopii(x)[0] == ts] or [0]) + 1  # nigdy nie używa starego numeru
        nazwa = "kopia-%s.json" % ts if nast == 1 else "kopia-%s-%d.json" % (ts, nast)
        with self.blokada:
            _zapisz_bajty(os.path.join(d, nazwa), dane)   # zapis atomowy: odczyt nigdy nie widzi pół pliku
            for stara in sorted((x for x in os.listdir(d) if _klucz_kopii(x)[0]), key=_klucz_kopii)[:-KOPII]:
                try:
                    os.remove(os.path.join(d, stara))
                except OSError:
                    pass
        return nazwa

    def kopie(self):
        d = os.path.join(self.kat, "kopie")
        if not os.path.isdir(d):
            return []
        out = []
        for x in sorted((x for x in os.listdir(d) if _klucz_kopii(x)[0]), key=_klucz_kopii, reverse=True):
            try:
                out.append({"plik": x, "bajty": os.path.getsize(os.path.join(d, x))})
            except OSError:
                pass   # usunięta przez równoległą rotację
        return out

    def kopia_sciezka(self, nazwa=None):
        l = self.kopie()
        if nazwa is None:
            nazwa = l[0]["plik"] if l else None
        if not nazwa or not re.fullmatch(r"kopia-\d{8}-\d{6}(?:-\d+)?\.json", nazwa):
            return None
        p = os.path.join(self.kat, "kopie", nazwa)
        return p if os.path.isfile(p) else None

    # ---- ceny paliw (Google Places New: places.fuelOptions); bez cache (warunki Google), z dobowym limitem zapytań
    def paliwo(self, lat, lon, promien):
        u = self.ust()
        klucz = u.get("googlePlacesKey") or ""
        if not klucz:
            raise BladApex("Brak klucza Google Places (wpisz w Stacji, sekcja Klucze).", 409)
        limit = int(u.get("placesLimitDobowy") or 200)
        with self.blokada:
            p = os.path.join(self.kat, "places_licznik.json")
            l = _wczytaj_json(p, {})
            dzien = time.strftime("%Y-%m-%d")
            if l.get("dzien") != dzien:
                l = {"dzien": dzien, "n": 0}
            if l["n"] >= limit:
                raise BladApex("Dobowy limit zapytań Google Places (%d) wyczerpany." % limit, 429)
            l["n"] += 1
            _zapisz_json(p, l)
        cialo = {"includedTypes": ["gas_station"], "maxResultCount": 20, "rankPreference": "DISTANCE",
                 "locationRestriction": {"circle": {"center": {"latitude": lat, "longitude": lon},
                                                    "radius": float(min(max(promien, 500), 50000))}}}
        r = urllib.request.Request(PLACES_URL, data=json.dumps(cialo).encode(), method="POST", headers={
            "Content-Type": "application/json", "X-Goog-Api-Key": klucz,
            "X-Goog-FieldMask": "places.id,places.displayName,places.location,places.fuelOptions"})
        try:
            with urllib.request.urlopen(r, timeout=10) as f:
                j = json.loads(f.read(2 << 20))
        except urllib.error.HTTPError as e:
            if e.code >= 500:
                self._zwroc_places(dzien)   # błąd po stronie Google nie zużywa dobowego limitu
            raise BladApex("Google Places odrzuciło zapytanie (HTTP %d) – sprawdź klucz, włączone Places API (New) i rozliczenia." % e.code, 502)
        except (urllib.error.URLError, OSError, ValueError):
            self._zwroc_places(dzien)
            raise BladApex("Google Places nie odpowiada.", 502)
        out = []
        for x in j.get("places", []):
            ceny = []
            for c in (x.get("fuelOptions") or {}).get("fuelPrices", []):
                m = c.get("price") or {}
                try:
                    cena = round(int(m.get("units") or 0) + (m.get("nanos") or 0) / 1e9, 3)
                except (TypeError, ValueError):
                    continue
                ceny.append({"typ": c.get("type"), "cena": cena, "waluta": m.get("currencyCode"), "czas": c.get("updateTime")})
            loc = x.get("location") or {}
            out.append({"id": x.get("id"), "nazwa": (x.get("displayName") or {}).get("text"), "lat": loc.get("latitude"),
                        "lon": loc.get("longitude"), "ceny": ceny})
        return {"stacje": out, "zapytan_dzis": l["n"], "limit": limit}

    def _zwroc_places(self, dzien):
        with self.blokada:
            p = os.path.join(self.kat, "places_licznik.json")
            l = _wczytaj_json(p, {})
            if l.get("dzien") == dzien and l.get("n", 0) > 0:
                l["n"] -= 1
                _zapisz_json(p, l)

    def places_licznik(self):
        l = _wczytaj_json(os.path.join(self.kat, "places_licznik.json"), {})
        return l.get("n", 0) if l.get("dzien") == time.strftime("%Y-%m-%d") else 0

    # ---- mapa na Stacji: pobranie opublikowanej paczki z katalogu (1.4.7)
    def mapa_na_stacji(self):
        """Co leży na Stacji (manifest.json obok map.zip) i stan pobierania z katalogu."""
        o = self.mapa_oferta()
        return {"mapa": o, "pobieranie": dict(self.pobieranie), "auto": self.ust().get("mapaAuto", True) is not False,
                "powiaty": self.powiaty_oferta(), "powiaty_blad": self.powiaty_blad}

    def _katalog(self):
        try:
            with urllib.request.urlopen(KATALOG_URL, timeout=20) as f:
                k = json.loads(f.read(1 << 20))
        except (urllib.error.URLError, OSError, ValueError):
            raise BladApex("Nie udało się odczytać katalogu pobierania.", 502)
        return k if isinstance(k, dict) else {}

    def _katalog_wpis(self, region):
        k = self._katalog()
        for m in k.get("mapy") or []:
            if isinstance(m, dict) and m.get("id") == region:
                if not (isinstance(m.get("sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", m["sha256"]) and isinstance(m.get("bytes"), int) and m["bytes"] > 0):
                    raise BladApex("Wpis mapy w katalogu jest niepełny.", 502)
                return m
        raise BladApex("W katalogu nie ma mapy „%s”." % region, 404)

    # ---- powiaty.json (1.4.15): kopia z katalogu na Stacji, serwowana w sieci domowej (/api/nav/apex/powiaty.json)
    def powiaty_oferta(self):
        """Oferta powiatów z dysku (powiaty.manifest.json obok powiaty.json); None, gdy brak albo plik nie zgadza się z opisem."""
        m = _wczytaj_json(os.path.join(self.mapa_kat, "powiaty.manifest.json"), None)
        try:
            rozm = os.path.getsize(os.path.join(self.mapa_kat, "powiaty.json"))
        except OSError:
            return None
        if (not isinstance(m, dict) or m.get("bytes") != rozm or not isinstance(m.get("sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", m["sha256"])):
            return None
        o = {x: m[x] for x in ("sha256", "bytes", "data", "liczba") if x in m}
        o["url"] = "/api/nav/apex/powiaty.json"
        return o

    def powiaty_pobierz(self, wymus=False):
        """Pobiera powiaty.json z katalogu (wpis „powiaty”: url https, bytes, sha256), sprawdza rozmiar, SHA-256 i kształt (FeatureCollection,
        każdy powiat z teryt 4 cyfry i nazwą) i dopiero wtedy podmienia plik i manifest. Zwraca zdanie dla strony."""
        w = self._katalog().get("powiaty")
        if not isinstance(w, dict):
            return "W katalogu nie ma wpisu „powiaty”."
        url, n, sha = w.get("url"), w.get("bytes"), w.get("sha256")
        if not (isinstance(url, str) and url.startswith("https://") and isinstance(n, int) and 1 <= n <= 5 << 20
                and isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha)):
            raise BladApex("Wpis „powiaty” w katalogu jest niepełny albo zły.", 502)
        teraz = self.powiaty_oferta()
        if teraz and teraz.get("sha256") == sha and not wymus:
            return "Powiaty na Stacji są aktualne (%s)." % w.get("data", "")
        try:
            with urllib.request.urlopen(url, timeout=30) as f:
                dane = f.read(n + 1)
        except (urllib.error.URLError, OSError):
            raise BladApex("Nie udało się pobrać powiatów z katalogu.", 502)
        if len(dane) != n or hashlib.sha256(dane).hexdigest() != sha:
            raise BladApex("Powiaty z katalogu nie przeszły sprawdzenia (rozmiar albo SHA-256).", 502)
        try:
            j = json.loads(dane.decode("utf-8"))
            cechy = j["features"]
            assert j["type"] == "FeatureCollection" and cechy
            assert all(re.fullmatch(r"\d{4}", str(c["properties"]["teryt"])) and c["properties"].get("nazwa") for c in cechy)
        except (ValueError, KeyError, TypeError, AssertionError):
            raise BladApex("Powiaty z katalogu mają zły kształt (oczekiwano FeatureCollection z polami teryt i nazwa).", 502)
        _zapisz_bajty(os.path.join(self.mapa_kat, "powiaty.json"), dane)
        _zapisz_json(os.path.join(self.mapa_kat, "powiaty.manifest.json"),
                     {"sha256": sha, "bytes": n, "data": w.get("data") or "", "liczba": len(cechy), "pobrano": _teraz()})
        return "Powiaty (%d, %s) są na Stacji." % (len(cechy), w.get("data", ""))

    def mapa_pobierz(self, region="polska", wymus=False):
        """Pobiera paczkę z katalogu (części z wydania na GitHubie), sprawdza SHA-256 każdej części i całości i dopiero wtedy
        podmienia map.zip i manifest.json (atomowo, stara paczka służy do końca). Zwraca zdanie dla strony."""
        if region not in MAPY_REGIONY:
            raise BladApex("Nieznany region.")
        if not self.blokada_mapy.acquire(blocking=False):
            return "Pobieranie mapy już trwa."
        try:
            wpis = self._katalog_wpis(region)
            czesci = wpis.get("czesci") or [{"url": wpis.get("url"), "bytes": wpis["bytes"], "sha256": wpis["sha256"]}]
            for c in czesci:
                if not (isinstance(c.get("url"), str) and c["url"].startswith("https://") and isinstance(c.get("bytes"), int)
                        and isinstance(c.get("sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", c["sha256"])):
                    raise BladApex("Wpis mapy w katalogu ma niepoprawną część.", 502)
            if sum(c["bytes"] for c in czesci) != wpis["bytes"]:
                raise BladApex("Rozmiary części w katalogu nie sumują się do rozmiaru paczki.", 502)
            teraz = self.mapa_oferta()
            if teraz and teraz.get("sha256") == wpis["sha256"] and not wymus:
                self.pobieranie = {"stan": "aktualna", "region": region, "sha256": wpis["sha256"][:16], "czas": _teraz()}
                return "Mapa na Stacji jest już aktualna (%s)." % wpis.get("data", "")
            wolne = shutil.disk_usage(self.mapa_kat).free
            potrzeba = wpis["bytes"] + 256 * 1024 * 1024
            if wolne < potrzeba:
                raise BladApex("Za mało miejsca na dysku Stacji: wolne %d MB, trzeba %d MB." % (wolne >> 20, potrzeba >> 20), 507)
            tmp = os.path.join(self.mapa_kat, "map.zip.pobieranie")
            self.pobieranie = {"stan": "pobieram", "region": region, "bytes": wpis["bytes"], "pobrano": 0, "start": _teraz()}
            calosc = hashlib.sha256()
            zapisano = 0
            try:
                with open(tmp, "wb") as out:
                    for c in czesci:
                        zapisano = self._pobierz_czesc(c, out, calosc, zapisano)
                if zapisano != wpis["bytes"] or calosc.hexdigest() != wpis["sha256"]:
                    raise BladApex("Suma kontrolna całej paczki się nie zgadza (pobrano %d B)." % zapisano, 502)
                try:
                    with zipfile.ZipFile(tmp) as z:
                        i = z.getinfo("map.pmtiles")
                        if i.compress_type != 0:
                            raise BladApex("map.pmtiles w paczce nie jest zapisany bez kompresji.", 502)
                        rozpakowane = sum(x.file_size for x in z.infolist())
                except (zipfile.BadZipFile, KeyError):
                    raise BladApex("Pobrana paczka nie jest poprawnym zipem z map.pmtiles.", 502)
            except BaseException as e:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                self.pobieranie = {"stan": "blad", "region": region, "blad": str(e)[:240], "czas": _teraz()}
                raise
            manifest = {"sha256": wpis["sha256"], "bytes": wpis["bytes"], "unpackedBytes": rozpakowane, "region": wpis.get("nazwa") or region,
                        "release": (wpis.get("url") or "").rsplit("/", 2)[-2] if wpis.get("url") else "", "built": wpis.get("data") or ""}
            _zapisz_json(os.path.join(self.mapa_kat, "manifest.json.nowy"), manifest)
            os.replace(tmp, os.path.join(self.mapa_kat, "map.zip"))
            os.replace(os.path.join(self.mapa_kat, "manifest.json.nowy"), os.path.join(self.mapa_kat, "manifest.json"))
            self.pobieranie = {"stan": "gotowa", "region": region, "sha256": wpis["sha256"][:16], "bytes": wpis["bytes"], "czas": _teraz()}
            return "Mapa %s (%s, %d MB) jest na Stacji." % (manifest["region"], manifest["built"], wpis["bytes"] >> 20)
        finally:
            self.blokada_mapy.release()

    def _pobierz_czesc(self, c, out, calosc, zapisano):
        """Pobiera jedną część do otwartego pliku; do 4 prób, kolejne wznawiają od miejsca przerwania (Range)."""
        czesc = hashlib.sha256()
        ma = 0
        for proba in range(4):
            r = urllib.request.Request(c["url"], headers={"Range": "bytes=%d-" % ma} if ma else {})
            try:
                with urllib.request.urlopen(r, timeout=60) as f:
                    if ma and getattr(f, "status", 200) != 206:       # serwer nie wznawia: zaczynamy tę część od nowa
                        out.seek(zapisano)
                        out.truncate()
                        czesc, ma = hashlib.sha256(), 0
                        continue
                    while True:
                        blok = f.read(1 << 20)
                        if not blok:
                            break
                        out.write(blok)
                        czesc.update(blok)
                        calosc.update(blok)
                        ma += len(blok)
                        self.pobieranie["pobrano"] = zapisano + ma
                if ma == c["bytes"]:
                    break
            except (urllib.error.URLError, OSError):
                if proba == 3:
                    raise BladApex("Pobieranie części mapy nie powiodło się (sieć).", 502)
        if ma != c["bytes"] or czesc.hexdigest() != c["sha256"]:
            raise BladApex("Część mapy nie przeszła sprawdzenia SHA-256.", 502)
        return zapisano + ma

    def petla_mapy(self, odstep=1800, pierwsza=120):
        """Co `odstep` s: gdy katalog ma nowszą paczkę Polski niż Stacja, pobiera ją (wyłączanie: mapaAuto=false w ustawieniach)."""
        time.sleep(pierwsza)
        while True:
            try:
                if self.ust().get("mapaAuto", True) is not False:
                    self.mapa_pobierz("polska")
            except Exception as e:       # noqa: BLE001 – pętla ma żyć; błąd zostaje w stanie pobierania
                self.pobieranie = dict(self.pobieranie, stan="blad", blad=str(e)[:240], czas=_teraz())
            try:
                if self.ust().get("mapaAuto", True) is not False:
                    self.powiaty_pobierz()
            except Exception as e:       # noqa: BLE001
                self.powiaty_blad = str(e)[:240]
            time.sleep(odstep)

    # ---- stan agenta map (status.json z Maca; wyświetlany ogólnie, bez zgadywania pól)
    def _agent_get(self, nazwa, timeout=6, limit=256 << 10):
        """GET <agent>/<nazwa> jako słownik JSON. Bez podążania za przekierowaniami (odpowiedź ma pochodzić z adresu agenta, nie skądinąd).
        Każdy inny wynik to BladApex z opisem: nie odpowiada / HTTP n / zły JSON / nie słownik."""
        r = urllib.request.Request(self._agent_baza() + "/" + nazwa)
        try:
            with urllib.request.build_opener(_BezPrzekierowan).open(r, timeout=timeout) as f:
                d = json.loads(f.read(limit))
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308):
                raise BladApex("agent map odsyła pod inny adres (HTTP %d): sprawdź adres agenta w sekcji Klucze" % e.code, 502)
            raise BladApex("agent map: HTTP %d" % e.code, 502)
        except (urllib.error.URLError, OSError):
            raise BladApex("agent map nie odpowiada", 502)
        except ValueError:
            raise BladApex("agent map zwrócił odpowiedź, która nie jest poprawnym JSON-em", 502)
        if not isinstance(d, dict):
            raise BladApex("agent map zwrócił nieoczekiwany kształt danych", 502)
        return d

    def agent_status(self):
        try:
            j = self._agent_get("status.json", 5, 128 << 10)
        except BladApex as e:
            return {"ustawiony": True, "ok": False, "blad": str(e)}
        pola = []
        for k, v in list(j.items())[:30]:
            if isinstance(v, (str, int, float, bool)) or v is None:
                pola.append([str(k)[:40], "" if v is None else str(v)[:200]])
        return {"ustawiony": True, "ok": True, "pola": pola}

    # ---- podgląd mapy w przeglądarce (1.4.6): kafle PMTiles czytane zakresami wprost z map.zip (paczka jest „zip -0”)
    def _paczka(self):
        import zipfile
        zp = os.path.join(self.mapa_kat, "map.zip")
        try:
            st = os.stat(zp)
        except OSError:
            raise BladApex("Brak paczki mapy na Stacji.", 404)
        klucz = (st.st_mtime_ns, st.st_size)
        if getattr(self, "_pacz", None) and self._pacz[0] == klucz:
            return self._pacz[1]
        with zipfile.ZipFile(zp) as z:
            wpisy = {i.filename: i for i in z.infolist()}
            try:
                man = json.loads(z.read("manifest.json"))
            except (KeyError, ValueError):
                raise BladApex("Paczka mapy bez manifest.json.", 409)
        kafle = wpisy.get(str(man.get("tiles") or ""))
        if not kafle or kafle.compress_type != 0:
            raise BladApex("Kafle w paczce są skompresowane albo ich brak; podgląd wymaga paczki „zip -0”.", 409)
        with open(zp, "rb") as f:
            f.seek(kafle.header_offset)
            nag = f.read(30)
            if nag[:4] != b"PK\x03\x04":
                raise BladApex("Uszkodzony nagłówek w map.zip.", 409)
            n, e = struct.unpack("<HH", nag[26:30])
        d = {"zip": zp, "man": man, "wpisy": wpisy, "kafle_od": kafle.header_offset + 30 + n + e, "kafle_dl": kafle.file_size}
        self._pacz = (klucz, d)
        return d

    def podglad_plik(self, nazwa):
        """Mały plik z paczki (styl, czcionki, ikony) – tylko z białej listy nazw."""
        import zipfile
        if not re.fullmatch(r"(style[\w.\-]*\.json|glyphs/[\w .,\-]+/\d+-\d+\.pbf|sprite[\w@.\-]*\.(?:json|png))", nazwa):
            raise BladApex("nie ma", 404)
        d = self._paczka()
        i = d["wpisy"].get(nazwa)
        if not i or i.file_size > (8 << 20):
            raise BladApex("nie ma", 404)
        with zipfile.ZipFile(d["zip"]) as z:
            return z.read(nazwa)

    def podglad_styl(self, tryb, noc):
        d = self._paczka()
        man = d["man"]
        nazwa = "style-%s-%s.json" % ("car" if tryb == "car" else "moto", "night" if noc else "day")
        if nazwa not in d["wpisy"]:
            nazwa = str(man.get("style") or "")
        return self.podglad_plik(nazwa), {x: man.get(x) for x in ("region", "built", "release")}

    # ---- budowa map przez agenta Maca (1.4.6): profil, Zbuduj, Opublikuj ze strony Stacji
    def _agent_baza(self):
        """Adres strony agenta map na Macu. Puste = domyślny; adres bez ścieżki (np. http://adres:8091) dostaje /apex-mapy,
        bo inaczej Stacja trafiałaby w ogólny status panelu (stan „?”) i polecenia dawałyby 404.
        1.4.12: to jedyny adres agenta; przycisk „Zbuduj”, stan i postęp budowy idą z niego (status = adres + /status.json)."""
        u = self.ust()
        a = (u.get("agentMapUrl") or "").strip().rstrip("/")
        if not a and (u.get("agentStatusUrl") or "").strip():      # sprzed 1.4.12: osobny adres statusu; baza = on bez /status.json
            a = re.sub(r"/status\.json$", "", u["agentStatusUrl"].strip().rstrip("/"))
        a = a or AGENT_DOMYSLNY
        czesci = urlsplit(a)
        if czesci.scheme not in ("http", "https") or not czesci.netloc:
            raise BladApex("Adres agenta map w sekcji Klucze jest niepoprawny (oczekiwano np. http://adres:8091/apex-mapy).", 409)
        if czesci.path in ("", "/"):
            a = a.rstrip("/") + "/apex-mapy"
        return a

    @staticmethod
    def _komunikat_agenta(html):
        """Zdanie agenta map z jego strony: `<p id=komunikat><b>…</b></p>` (starszy agent: `<p><b>…</b></p>`). Pierwsze `<b>` strony
        to stały opis („publikuje dopiero po twojej akceptacji”), a jej początek to nagłówek i profil, więc bez tego Stacja pokazywała
        je zamiast wyniku i zamiast powodu odmowy. "" gdy strona nie ma komunikatu."""
        m = re.search(r"<p(?:\s+id=[\"']?komunikat[\"']?)?\s*>\s*<b>([^<]*)</b>\s*</p>", html or "", flags=re.I)
        return re.sub(r"\s+", " ", html_unescape(m.group(1))).strip()[:400] if m else ""

    AGENT_LIMIT_S = 10
    AGENT_LIMIT_KONTROLA_S = 45    # aplikacja_publikuj: agent przed odpowiedzią sprawdza podpis pliku i numer w katalogu na GitHubie
    AGENT_LIMIT_DLUGIE_S = 150     # budowa_usun i zasoby_sprzataj: agent odpowiada dopiero po skasowaniu (budowa to ok. 100 GB)

    def _agent_post(self, sciezka, pola, tryb="api"):
        """Polecenie dla agenta map (formularz; agent odpowiada stroną HTML z komunikatem, patrz _komunikat_agenta).
        Zwraca komunikat agenta TYLKO, gdy agent wiarygodnie potwierdził przyjęcie polecenia:
          tryb "api"      (zadania, parametry, podpis, zatrzymaj/wznów, tablet, budowy, zasoby): HTTP 200 albo 202 i komunikat;
          tryb "zlecenie" (buduj, wstrzymaj, wznów, publikuj, ciekawe_*): HTTP 200 i komunikat zaczynający się od „Zlecono”;
          tryb "profil":  HTTP 200 i komunikat „Profil … zapisany”.
        Wszystko inne (przekierowanie, kod błędu, strona bez komunikatu, „Nieznana operacja”) to BladApex: Stacja nie zgaduje sukcesu."""
        p = dict(pola)
        dlugie = p.get("op") == "budowa_usun" or (p.get("op") == "zasoby_sprzataj" and p.get("potwierdzam") == "tak")
        limit_s = self.AGENT_LIMIT_DLUGIE_S if dlugie else self.AGENT_LIMIT_KONTROLA_S if p.get("op") == "aplikacja_publikuj" else self.AGENT_LIMIT_S
        dane = urlencode(pola).encode()
        if len(dane) > 3900:
            raise BladApex("Za dużo pól dla agenta map.")
        r = urllib.request.Request(self._agent_baza() + sciezka, data=dane,
                                   headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.build_opener(_BezPrzekierowan).open(r, timeout=limit_s) as f:
                kod = getattr(f, "status", 200)
                html = f.read(64 << 10).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308):
                # 1.7: przekierowanie nie jest potwierdzeniem. Agent potwierdza polecenie stroną z komunikatem (HTTP 200);
                # przekierowanie oznacza zwykle zły adres albo stronę logowania Maca, więc wynik polecenia jest nieznany.
                raise BladApex("Agent map odpowiedział przekierowaniem (HTTP %d → %s) zamiast potwierdzenia. Polecenie mogło nie dotrzeć: "
                               "sprawdź stan poniżej i adres agenta w Kluczach." % (e.code, (e.headers.get("Location") or "?")[:80]), 502)
            if e.code == 403:
                raise BladApex("Agent map nie wpuszcza Stacji (HTTP 403): Mac musi dopisać adres Stacji do listy dozwolonych.", 502)
            # 18.12: agent podaje powód odmowy w treści strony; bez tego Stacja pokazywała samo „HTTP 409”.
            powod = ""
            try:
                tresc = e.read(64 << 10).decode("utf-8", "replace")
                powod = self._komunikat_agenta(tresc)
                if not powod and "Mapy Apex" not in tresc:      # inna, prosta strona odmowy (nie pełna strona agenta)
                    m = re.search(r"<b>(.*?)</b>", tresc, flags=re.S)
                    if m:
                        powod = re.sub(r"\s+", " ", html_unescape(re.sub(r"<[^>]+>", " ", m.group(1)))).strip()[:240]
            except (OSError, ValueError):
                pass
            raise BladApex("Agent map odmówił: %s" % powod if powod else "Agent map: HTTP %d" % e.code, 409 if e.code == 409 else 502)
        except (urllib.error.URLError, OSError) as e:
            if limit_s > self.AGENT_LIMIT_S and "timed out" in str(getattr(e, "reason", e)).lower():
                raise BladApex("Agent map nie skończył w %d s. Polecenie mogło zostać przyjęte i nadal trwać na Macu: odśwież stan za chwilę, zanim je powtórzysz." % limit_s, 502)
            raise BladApex("Agent map nie odpowiada (%s). Polecenie nie zostało przyjęte." % str(getattr(e, "reason", e))[:80], 502)
        if kod not in (200, 202):        # 202 = agent przyjął pracę w tle (wysyłka na tablet); inne kody nie są potwierdzeniem
            raise BladApex("Agent map odpowiedział HTTP %d bez potwierdzenia polecenia." % kod, 502)
        kom = self._komunikat_agenta(html)
        if not kom and p.get("op") == "zasoby_sprzataj" and p.get("potwierdzam") != "tak":
            # §9.3: „Posprzątaj zasoby” bez potwierdzenia nic nie zmienia; agent podaje wynik clean --na-sucho („do zwolnienia X GB”).
            # To jedyny przypadek, gdy czytamy zdanie z treści strony: jest to odczyt, a nie potwierdzenie wykonania operacji.
            t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
            t = re.sub(r"\s+", " ", html_unescape(re.sub(r"<[^>]+>", " ", t))).strip()
            z = re.search(r"((?:[^.]|\.\d)*do zwolnienia(?:[^.]|\.\d)*\.?)", t, flags=re.I)
            kom = z.group(1).strip()[:240] if z else ""
        if not kom:
            raise BladApex("Agent map odpowiedział, ale nie potwierdził polecenia (brak komunikatu). Sprawdź stan poniżej.", 502)
        if tryb == "zlecenie" and not kom.startswith("Zlecono"):
            raise BladApex("Agent map nie przyjął polecenia: %s" % kom, 502)
        if tryb == "profil" and not (kom.startswith("Profil") and "zapisany" in kom and "niezapisany" not in kom):
            raise BladApex("Agent map nie zapisał profilu: %s" % kom, 502)
        return kom

    def mapy_stan(self):
        """Stan agenta (status.json) + opublikowane wydania z publicznego katalogu + zapisany wybór na region."""
        out = {"wybor": self.mapy_wybor(), "regiony": MAPY_REGIONY, "warstwy": MAPY_WARSTWY, "stacja_mapa": self.mapa_na_stacji(),
               "sprawdzono": _teraz()}
        try:
            out["agent"] = self._agent_get("status.json", 15)
            if "status" not in out["agent"]:
                out.pop("agent")
                out["agent_blad"] = "adres agenta map nie zwraca stanu agenta (brak pola status): sprawdź adres w sekcji Klucze, powinien kończyć się na /apex-mapy"
        except BladApex as e:
            out["agent_blad"] = str(e)
        out["harmonogram"] = self.agent_json("harmonogram.json")
        out["parametry"] = self.agent_json("parametry.json")
        try:
            with urllib.request.urlopen(KATALOG_URL, timeout=6) as f:
                k = json.loads(f.read(256 << 10))
            out["opublikowane"] = [{x: m.get(x) for x in ("id", "nazwa", "data", "bytes", "url", "sha256") if x in m or x != "sha256"}
                                   for m in (k.get("mapy") or []) if isinstance(m, dict)]
        except (urllib.error.URLError, OSError, ValueError, AttributeError):
            out["katalog_blad"] = "nie udało się odczytać katalogu pobierania"
        return out

    def mapy_wybor(self):
        w = _wczytaj_json(os.path.join(self.kat, "mapy-wybor.json"), {})
        return w if isinstance(w, dict) else {}

    def mapy_zapisz_profil(self, region, budynki, pola):
        if region not in MAPY_REGIONY:
            raise BladApex("Nieznany region.")
        if budynki not in ("wyl", "uproszczone", "pelne"):
            raise BladApex("Budynki: wyl, uproszczone albo pelne.")
        znane = {w[0] for w in MAPY_WARSTWY}
        if pola is not None and not isinstance(pola, list):
            raise BladApex("Warstwy: lista nazw.")
        wl = sorted({str(x) for x in (pola or []) if str(x) in znane})
        f = [("id", region), ("budynki", budynki)] + [(x, "tak") for x in wl]
        odp = self._agent_post("/profil", f, "profil")
        # 1.7: wybór zapisujemy u siebie dopiero, gdy agent go przyjął; inaczej strona pokazywałaby profil, którego agent nie ma
        with self.blokada:
            w = self.mapy_wybor()
            w[region] = {"budynki": budynki, "pola": wl, "zmieniono": _teraz()}
            _zapisz_json(os.path.join(self.kat, "mapy-wybor.json"), w)
        return odp

    def mapy_akcja(self, op, region, potwierdzam):
        if op not in ("buduj_wymus", "buduj", "wstrzymaj", "wznow", "publikuj", "ciekawe_teraz", "ciekawe_zatwierdz", "ciekawe_odrzuc"):
            raise BladApex("Nieznane polecenie.")
        f = [("op", op)]
        if op not in ("wstrzymaj", "wznow", "ciekawe_teraz", "ciekawe_zatwierdz", "ciekawe_odrzuc"):
            if region not in MAPY_REGIONY:
                raise BladApex("Nieznany region.")
            f.append(("id", region))
        if op == "publikuj":
            if potwierdzam is not True:
                raise BladApex("Publikacja wymaga potwierdzenia.")
            powod, sha = self.bramka_publikacji(region)
            if powod:
                raise BladApex("Publikacja zablokowana przez bramkę wydania: " + powod, 409)
            f.append(("potwierdzam", "tak"))
            f.append(("sha256", sha))     # agent może sprawdzić, że publikuje tę samą paczkę, którą dopuściła bramka (starszy agent pole pomija)
        odp = self._agent_post("/akcja", f, "zlecenie")
        if op == "publikuj":
            return "Agent przyjął zlecenie publikacji. To jeszcze nie jest potwierdzenie publikacji: wynik pojawi się w stanie agenta i w katalogu. (%s)" % odp
        return odp

    # ---- aplikacja dla kolegów (1.8.0): wydanie na publicznej półce robi Mac z pliku, który sam zbudował (lokalne-ai apex_aplikacja.py)
    def aplikacja_kolegow(self):
        """Co mają koledzy, co jest bieżące na Stacji i czy Mac pozwala to wydać. "mozna" jest True tylko po jawnej zgodzie bramki Maca
        dla sumy SHA-256 bieżącej wersji; każdy brak odpowiedzi to odmowa z powodem."""
        b = self.biezaca()
        out = {"biezaca": {x: b.get(x) for x in ("versionCode", "versionName", "bytes", "sha256")} if b else None,
               "u_kolegow": None, "mozna": False, "powody": [], "kontrole": [], "zmiany": [], "zrodla": "", "stan": {}, "sprawdzono": _teraz()}
        g = None
        try:
            g = self._agent_get("aplikacja.json" + ("?kod=%d&sha256=%s" % (b["versionCode"], b["sha256"]) if b else ""), 45)
            if not isinstance(g.get("stan"), dict):
                raise BladApex("Mac nie zna jeszcze publikacji aplikacji (potrzebna aktualizacja panelu na Macu)", 502)
        except BladApex as e:
            stary = "JSON-em" in str(e) or "HTTP 404" in str(e)      # panel sprzed 28.12 odpowiada na ten adres stroną HTML albo 404
            g, out["agent_blad"] = None, "Mac nie zna jeszcze publikacji aplikacji (potrzebna aktualizacja panelu na Macu)" if stary else str(e)
        if g:
            out["stan"] = {x: g["stan"].get(x) for x in ("status", "krok", "blad", "versionCode", "versionName", "zmieniono", "opublikowano")}
        u = g.get("u_kolegow") if g else None
        if not isinstance(u, dict):
            try:
                u = self._katalog().get("aplikacja")
            except BladApex as e:
                out["katalog_blad"] = str(e)
        if isinstance(u, dict):
            out["u_kolegow"] = {x: u.get(x) for x in ("versionCode", "versionName", "sha256")}
        if not b:
            out["powody"] = ["na Stacji nie ma żadnej wersji aplikacji"]
            return out
        if b.get("reczne"):
            out["powody"] = ["wersja była wgrana z numerem wpisanym ręcznie, bez sprawdzenia pliku"]
            return out
        if not g:
            out["powody"] = [out["agent_blad"]]
            return out
        br = g.get("bramka") if isinstance(g.get("bramka"), dict) else {}
        out["kontrole"] = [{x: str(k.get(x) or "")[:200] for x in ("id", "stan", "opis")} for k in (g.get("kontrole") or []) if isinstance(k, dict)][:20]
        out["zmiany"] = [str(z)[:500] for z in (g.get("zmiany") or [])][:20]
        out["zrodla"] = str(g.get("zrodla") or "")
        if br.get("dozwolone") is True and br.get("sha256") == b["sha256"]:
            out["mozna"] = True
        else:
            out["powody"] = [str(p)[:200] for p in (br.get("powody") or [])][:6] or ["Mac nie potwierdził, że tę wersję można wydać"]
        return out

    def aplikacja_opublikuj(self, vc, sha256, potwierdz):
        """Zlecenie publikacji bieżącej wersji. Sprawdza potwierdzenie, że to nadal ta sama wersja i że plik na dysku ma zapisaną sumę;
        resztę (podpis, numer, wynik budowy) sprawdza Mac i odmawia sam."""
        if potwierdz is not True:
            raise BladApex("Publikacja wymaga potwierdzenia.")
        b = self.biezaca()
        if not b or b["versionCode"] != vc or b["sha256"] != sha256:
            raise BladApex("Bieżąca wersja zmieniła się od czasu otwarcia strony. Sprawdź jeszcze raz, co chcesz opublikować.", 409)
        if b.get("reczne"):
            raise BladApex("Tej wersji nie można opublikować: numer był wpisany ręcznie, bez sprawdzenia pliku.", 409)
        if _sha(os.path.join(self.wersje, str(vc), "apex.apk")) != sha256:
            raise BladApex("Plik tej wersji na Stacji jest uszkodzony (inna suma SHA-256). Wgraj go jeszcze raz.", 409)
        return self._agent_post("/akcja", [("op", "aplikacja_publikuj"), ("kod", str(vc)), ("sha256", sha256), ("potwierdzam", "tak")], "zlecenie")

    BRAMKI_BLOKUJACE = ("blad", "fail", "zablokowane")

    def bramka_publikacji(self, region):
        """Bramka wydania egzekwowana na serwerze, zasada „brak wiarygodnego potwierdzenia = brak zgody” (fail-closed od 1.7).
        Publikacja przechodzi tylko, gdy świeżo odczytany status.json agenta (bez przekierowań) mówi JAWNIE:
        status „gotowa_do_publikacji”, ten sam region, bramka_publikacji.dozwolone === true, żadna kontrola z bramki[] w stanie blokującym
        i paczka z sumą SHA-256. Agent bez pola bramka_publikacji (starszy) nie daje potwierdzenia, więc publikacja ze Stacji jest
        odmawiana do czasu aktualizacji agenta (kontrakt: stacja/README.md, „Bramka publikacji”). Nie ma obejścia.
        Zwraca (powód odmowy, "") albo ("", sha256 paczki)."""
        try:
            g = self._agent_get("status.json", 15)
        except BladApex as e:
            return "nie można odczytać stanu agenta map (%s), więc nie ma potwierdzenia gotowości" % e, ""
        if g.get("status") != "gotowa_do_publikacji":
            return "agent nie zgłasza paczki gotowej do publikacji (stan: %s)" % str(g.get("status"))[:40], ""
        if g.get("region") != region:
            return "agent ma gotową paczkę innego regionu (%s), nie „%s”" % (str(g.get("region"))[:40], region), ""
        b = g.get("bramka_publikacji")
        if not isinstance(b, dict):
            return ("agent map nie podaje wyniku bramki publikacji (pole bramka_publikacji). Stacja publikuje tylko po jawnej zgodzie bramki; "
                    "potrzebna aktualizacja agenta map"), ""
        if b.get("tryb") == "integracja":
            # mapgen/KONTRAKT.md §9.2: paczka integration_only jest tylko na tablet; „dozwolone” w trybie integracji nie znaczy „publikuj”
            return "paczka ma znacznik tylko integracja (integration_only): jest na tablet, nie do publikacji dla kolegów", ""
        if b.get("dozwolone") is not True:
            powody = b.get("powody")
            return ("; ".join(str(x) for x in powody)[:300] if isinstance(powody, list) and powody else "agent nie dopuszcza publikacji"), ""
        bramki = g.get("bramki")
        if bramki is not None and not isinstance(bramki, list):
            return "lista kontroli (bramki) w stanie agenta jest nieczytelna", ""
        zle = [str(x.get("id"))[:40] if isinstance(x, dict) else "?" for x in (bramki or [])
               if not isinstance(x, dict) or str(x.get("stan")).lower() in self.BRAMKI_BLOKUJACE]
        if zle:
            return "niezaliczone kontrole: " + ", ".join(zle), ""
        pk = g.get("paczka")
        sha = pk.get("sha256") if isinstance(pk, dict) else None
        if not (isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha)):
            return "agent nie podaje sumy SHA-256 paczki, więc nie wiadomo, co miałoby zostać opublikowane", ""
        return "", sha

    def bramka_publikacji_odmowa(self, region="polska"):
        """Zgodność nazwy sprzed 1.7: sam powód odmowy ("" = wolno)."""
        return self.bramka_publikacji(region)[0]

    POLECENIA_AGENTA = ("zadanie_wlacz", "zadanie_wylacz", "zadanie_termin", "zadanie_uruchom", "parametr_ustaw", "parametr_domyslny", "parametr_cofnij", "podpisz", "budowa_zatrzymaj", "budowa_wznow",
                        "tablet_wyslij", "budowa_usun", "zasoby_sprzataj")
    ID_BUDOWY = r"[0-9]{8}-[0-9]{6}"      # mapgen/KONTRAKT.md §9.3: `id` budowy (RRRRMMDD-GGMMSS) tylko dla budowa_usun

    def mapy_polecenie(self, op, pola):
        """Polecenia nowego API agenta map (harmonogram, zadania, parametry z historią). Walidację zakresów i opisy robi agent; Stacja sprawdza tylko kształt."""
        if op not in self.POLECENIA_AGENTA:
            raise BladApex("Nieznane polecenie.")
        f = [("op", op)]
        if op == "budowa_usun":
            if not re.fullmatch(self.ID_BUDOWY, str(pola.get("id") or "")):
                raise BladApex("Usunąć można tylko budowę o identyfikatorze RRRRMMDD-GGMMSS.")
            if pola.get("potwierdzam") is not True:
                raise BladApex("Usunięcie budowy wymaga potwierdzenia.")
        for k in ("id", "wartosc", "wpis", "dzien", "okno_od", "okno_do"):
            if pola.get(k) not in (None, ""):
                w = str(pola[k])[:80]
                if k == "id" and not re.fullmatch(self.ID_BUDOWY if op == "budowa_usun" else r"[a-z_-]{2,40}", w):
                    raise BladApex("Nieznany identyfikator.")
                if k == "wpis" and not w.isdigit():
                    raise BladApex("Numer wpisu historii musi być liczbą.")
                f.append((k, w))
        if pola.get("potwierdzam") is True:
            f.append(("potwierdzam", "tak"))
        return self._agent_post("/akcja", f)

    def agent_json(self, nazwa):
        """GET <agent>/<nazwa> jako JSON albo None (stary agent bez nowego API odpowie 404: widok się wtedy chowa)."""
        try:
            return self._agent_get(nazwa, 6, 512 << 10)
        except BladApex:
            return None

    # ---- stan usług
    def stan_uslug(self):
        out = {}
        try:
            host = EKIPA_URL.split("//")[-1].split("/")[0]
            import socket
            with socket.create_connection((host.split(":")[0], int(host.split(":")[1]) if ":" in host else 80), timeout=3):
                out["ekipa"] = True
        except (OSError, ValueError):
            out["ekipa"] = False
        m = self.mapa()
        out["mapa"] = m.get("ok") if m.get("ustawiona") else None
        out["places_dzis"] = self.places_licznik()
        out["korki"] = self.zuzycie_korkow()
        out["tomtom"] = bool(self.ust().get("tomtomKey"))
        out["here"] = bool(self.ust().get("hereKey"))
        return out

    # ---- diagnostyka (1.7): jeden model stanu wszystkich usług, z którymi Stacja współpracuje
    DIAG_PAMIEC_S = 15          # tyle sekund wynik jest podawany z pamięci (strona odpytuje co 20 s; nie zalewamy usług kontrolami)
    DIAG_LIMIT_S = 9            # kontrola, która nie zdąży, dostaje UNKNOWN (nie blokuje strony)
    TABLET_TERAZ_S = 600        # tablet „połączony teraz”, gdy pytał w ostatnich 10 minutach

    def diagnostyka(self, swieza=False):
        """Lista usług w jednym kształcie: id, nazwa, status (OK / DEGRADED / ERROR / UNKNOWN / DISABLED), zrodlo (skąd wiadomo),
        sprawdzono (kiedy wykonano kontrolę), wiek_s (wiek danych, na których opiera się status), komunikat, dostepna (czy usługa
        w ogóle odpowiada: true / false / null gdy nie dotyczy albo nie wiadomo), blad (tekst błędu albo null).
        Zasady: brak odpowiedzi nigdy nie jest OK; sam fakt, że port odpowiada, nie jest OK (wtedy UNKNOWN albo DEGRADED);
        stary odczyt nie udaje bieżącego (wiek_s); usługa nieskonfigurowana to DISABLED, nie błąd."""
        with self.blokada_diag:
            if not swieza and self._diag[1] is not None and time.time() - self._diag[0] < self.DIAG_PAMIEC_S:
                return dict(self._diag[1], z_pamieci=True, wiek_s=int(time.time() - self._diag[0]))
            kontrole = [("stacja", "Stacja (ten serwer)", self._d_stacja), ("aktualizator", "Aktualizator Stacji", self._d_aktualizator),
                        ("tablet", "Tablet z aplikacją Apex", self._d_tablet), ("agent_map", "Agent map (Mac)", self._d_agent),
                        ("katalog", "Katalog pobierania (GitHub)", self._d_katalog), ("mapa_stacja", "Mapa na Stacji", self._d_mapa_stacja),
                        ("mapy_koledzy", "Serwer map i kodów dla kolegów", self._d_serwer_map), ("koledzy", "Klucze kolegów", self._d_koledzy),
                        ("ekipa", "Serwis Ekipy", self._d_ekipa), ("dodatek", "Dodatek tras w Home Assistant", self._d_dodatek),
                        ("silnik_map", "Silnik map (paczka w domu)", self._d_silnik),
                        ("korki_tomtom", "Korki TomTom", lambda: self._d_klucz("tomtomKey", "korki TomTom")),
                        ("korki_here", "Korki HERE", lambda: self._d_klucz("hereKey", "korki HERE")),
                        ("paliwo_google", "Ceny paliw (Google Places)", self._d_places)]
            wyniki = {}
            wspolne = {}          # wyniki dzielone między kontrolami jednego przebiegu (katalog)

            def jedna(ident, f):
                t0 = time.time()
                try:
                    w = f() if ident != "katalog" and ident != "mapa_stacja" else f(wspolne)
                except BladApex as e:
                    w = {"status": "ERROR", "komunikat": str(e), "blad": str(e)}
                except Exception as e:      # noqa: BLE001 – błąd kontroli to brak wiedzy o usłudze, nie awaria strony
                    w = {"status": "UNKNOWN", "komunikat": "kontrola nie powiodła się (%s)" % type(e).__name__, "blad": type(e).__name__}
                w["trwalo_ms"] = int((time.time() - t0) * 1000)
                wyniki[ident] = w

            watki = []
            for ident, _, f in kontrole:
                if ident == "mapa_stacja":
                    continue                      # liczona po katalogu, w tym samym wątku
                if ident == "katalog":
                    def obie(f=f):
                        jedna("katalog", f)
                        jedna("mapa_stacja", self._d_mapa_stacja)
                    t = threading.Thread(target=obie, daemon=True)
                else:
                    t = threading.Thread(target=jedna, args=(ident, f), daemon=True)
                t.start()
                watki.append(t)
            koniec = time.time() + self.DIAG_LIMIT_S
            for t in watki:
                t.join(max(0.0, koniec - time.time()))
            teraz = _teraz()
            uslugi = []
            for ident, nazwa, _ in kontrole:
                w = dict(wyniki.get(ident) or {"status": "UNKNOWN", "blad": "limit czasu",
                                               "komunikat": "kontrola nie zdążyła w %d s; stan nieznany" % self.DIAG_LIMIT_S})
                if w.get("status") not in ("OK", "DEGRADED", "ERROR", "UNKNOWN", "DISABLED"):
                    w["status"] = "UNKNOWN"
                uslugi.append({"id": ident, "nazwa": nazwa, "status": w["status"], "zrodlo": w.get("zrodlo") or "", "sprawdzono": teraz,
                               "wiek_s": w.get("wiek_s", 0), "komunikat": str(w.get("komunikat") or "")[:300],
                               "dostepna": w.get("dostepna"), "blad": (str(w["blad"])[:300] if w.get("blad") else None),
                               "trwalo_ms": w.get("trwalo_ms")})
            podsumowanie = {k: sum(1 for u in uslugi if u["status"] == k) for k in ("OK", "DEGRADED", "ERROR", "UNKNOWN", "DISABLED")}
            wynik = {"sprawdzono": teraz, "uslugi": uslugi, "podsumowanie": podsumowanie, "z_pamieci": False, "wiek_s": 0}
            self._diag = (time.time(), wynik)
            return wynik

    @staticmethod
    def _ile_temu(s):
        s = int(max(0, s))
        if s < 120:
            return "%d s temu" % s
        if s < 2 * 3600:
            return "%d min temu" % (s // 60)
        if s < 2 * 86400:
            return "%d h temu" % (s // 3600)
        return "%d dni temu" % (s // 86400)

    @staticmethod
    def _wiek_tekstu(ts):
        """Wiek znacznika „RRRR-MM-DD GG:MM[:SS]” w sekundach albo None."""
        for wzor in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
            try:
                return max(0, int(time.time() - time.mktime(time.strptime(str(ts)[:19], wzor))))
            except (ValueError, OverflowError):
                continue
        return None

    def _d_stacja(self):
        z = "dysk i pliki danych Stacji"
        try:
            wolne = shutil.disk_usage(self.kat).free
        except OSError as e:
            return {"status": "ERROR", "zrodlo": z, "komunikat": "nie można odczytać stanu dysku danych", "blad": e.strerror, "dostepna": True}
        self.ust()                                  # uszkodzone ustawienia bez kopii = BladApex = ERROR z opisem
        self._koledzy_czytaj()
        mb = wolne >> 20
        if mb < 300:
            return {"status": "ERROR", "zrodlo": z, "dostepna": True, "blad": "brak miejsca",
                    "komunikat": "prawie brak miejsca na dysku (%d MB): zapisy i pobieranie mapy mogą się nie udać" % mb}
        if ODTWORZONE:
            return {"status": "DEGRADED", "zrodlo": z, "dostepna": True,
                    "komunikat": "plik %s był uszkodzony i został odtworzony z kopii (%s); sprawdź ustawienia" % (
                        ", ".join(sorted(ODTWORZONE)), max(ODTWORZONE.values()))}
        if mb < 2048:
            return {"status": "DEGRADED", "zrodlo": z, "dostepna": True, "komunikat": "mało miejsca na dysku: %d MB (nowa mapa się nie zmieści)" % mb}
        return {"status": "OK", "zrodlo": z, "dostepna": True, "komunikat": "wersja %s, wolne %.1f GB" % (WERSJA_STACJI or "?", wolne / 1e9)}

    def _d_aktualizator(self):
        z = "znaczniki aktualizatora (systemd)"
        if AKTUALIZACJA is None:
            return {"status": "UNKNOWN", "zrodlo": z, "komunikat": "brak danych o aktualizatorze"}
        a = AKTUALIZACJA()
        wiek = self._wiek_tekstu(a.get("sprawdzono")) if a.get("sprawdzono") else None
        if a.get("stoi"):
            return {"status": "ERROR", "zrodlo": z, "komunikat": str(a["stoi"]), "blad": str(a["stoi"]), "wiek_s": wiek or 0, "dostepna": False}
        if not a.get("sprawdzono"):
            return {"status": "UNKNOWN", "zrodlo": z, "komunikat": "aktualizator jeszcze nie sprawdzał repozytorium"}
        if not a.get("przycisk"):
            return {"status": "DEGRADED", "zrodlo": z, "wiek_s": wiek or 0, "dostepna": True,
                    "komunikat": "sprawdza co godzinę (ostatnio %s), ale brak jednostki przycisku „Zaktualizuj teraz”" % a["sprawdzono"]}
        return {"status": "OK", "zrodlo": z, "wiek_s": wiek or 0, "dostepna": True, "komunikat": "ostatnie sprawdzenie %s" % a["sprawdzono"]}

    def _d_tablet(self):
        z = "ostatnie żądanie aplikacji (kontakt.json)"
        if not self.klucz_app():
            return {"status": "DISABLED", "zrodlo": z, "komunikat": "brak klucza aplikacji: tablet dostaje odmowę (401)"}
        k = self.kontakt
        if not isinstance(k, dict) or not k.get("ts"):
            return {"status": "UNKNOWN", "zrodlo": z, "komunikat": "tablet jeszcze się nie połączył"}
        wiek = self._wiek_tekstu(k["ts"])
        opis = "%s%s" % (k.get("ip") or "?", (", Apex " + str(k["wersja"])) if k.get("wersja") else "")
        if wiek is not None and wiek <= self.TABLET_TERAZ_S:
            return {"status": "OK", "zrodlo": z, "wiek_s": wiek, "dostepna": True, "komunikat": "łączy się teraz (%s; %s)" % (self._ile_temu(wiek), opis)}
        return {"status": "UNKNOWN", "zrodlo": z, "wiek_s": wiek or 0, "dostepna": None,
                "komunikat": "ostatni kontakt %s (%s; %s). Tablet bywa wyłączony albo poza domem, więc brak kontaktu nie jest błędem" % (
                    k["ts"], self._ile_temu(wiek) if wiek is not None else "?", opis)}

    def _d_agent(self):
        z = "status.json agenta map"
        try:
            g = self._agent_get("status.json", 6)
        except BladApex as e:
            odp = "nie odpowiada" not in str(e)
            return {"status": "ERROR", "zrodlo": z, "komunikat": str(e), "blad": str(e), "dostepna": odp}
        st = g.get("status")
        if not isinstance(st, str):
            return {"status": "ERROR", "zrodlo": z, "dostepna": True, "blad": "brak pola status",
                    "komunikat": "adres odpowiada, ale to nie jest stan agenta map (brak pola status)"}
        wiek = self._wiek_tekstu(g.get("zmieniono")) if g.get("zmieniono") else None
        od = (", ostatnia zmiana stanu %s" % self._ile_temu(wiek)) if wiek is not None else ""
        if st == "blad":
            return {"status": "DEGRADED", "zrodlo": z, "dostepna": True, "wiek_s": wiek or 0, "blad": str(g.get("blad") or "")[:200] or None,
                    "komunikat": "agent odpowiada; ostatnia operacja zakończyła się błędem: %s" % (str(g.get("blad") or "bez opisu")[:160])}
        if st in ("buduje", "publikuje") and wiek is not None and wiek > 12 * 3600:
            return {"status": "DEGRADED", "zrodlo": z, "dostepna": True, "wiek_s": wiek,
                    "komunikat": "agent zgłasza „%s”, ale stan nie zmienił się od %s: sprawdź, czy praca nie stanęła" % (st, self._ile_temu(wiek))}
        return {"status": "OK", "zrodlo": z, "dostepna": True, "wiek_s": wiek or 0, "komunikat": "odpowiada, stan: %s%s" % (st[:40], od)}

    def _d_katalog(self, wspolne):
        z = "katalog.json (apex-pobieranie)"
        try:
            k = self._katalog()
        except BladApex as e:
            wspolne["katalog"] = None
            return {"status": "ERROR", "zrodlo": z, "komunikat": "katalog pobierania nie odpowiada (internet albo GitHub)", "blad": str(e), "dostepna": False}
        wspolne["katalog"] = k
        mapy = [m for m in (k.get("mapy") or []) if isinstance(m, dict)] if isinstance(k.get("mapy"), list) else None
        if not mapy:
            return {"status": "DEGRADED", "zrodlo": z, "dostepna": True, "komunikat": "katalog odpowiada, ale nie ma w nim żadnej mapy"}
        pl = next((m for m in mapy if m.get("id") == "polska"), None)
        return {"status": "OK", "zrodlo": z, "dostepna": True,
                "komunikat": "map w katalogu: %d%s" % (len(mapy), (", Polska z %s" % pl.get("data")) if pl and pl.get("data") else "")}

    def _d_mapa_stacja(self, wspolne):
        z = "plik map.zip na Stacji i katalog"
        o = self.mapa_oferta()
        pb = dict(self.pobieranie)
        if pb.get("stan") == "pobieram" and self.blokada_mapy.locked():
            proc = int(100 * (pb.get("pobrano") or 0) / pb["bytes"]) if pb.get("bytes") else 0
            return {"status": "OK" if o else "DEGRADED", "zrodlo": z, "dostepna": bool(o),
                    "komunikat": "trwa pobieranie nowej mapy (%d%%)%s" % (proc, "; dotychczasowa nadal jest podawana" if o else "; tablet nie ma jeszcze czego pobrać")}
        if not o:
            return {"status": "DEGRADED", "zrodlo": z, "dostepna": False, "blad": pb.get("blad"),
                    "komunikat": "brak mapy na Stacji: tablet w domu jej stąd nie pobierze%s" % ((". Ostatni błąd: " + str(pb["blad"])) if pb.get("blad") else "")}
        opis = "%s %s" % (o.get("region") or "", o.get("built") or "")
        k = wspolne.get("katalog")
        wpis = next((m for m in (k.get("mapy") or []) if isinstance(m, dict) and m.get("id") == "polska"), None) if isinstance(k, dict) else None
        if pb.get("stan") == "blad":
            return {"status": "DEGRADED", "zrodlo": z, "dostepna": True, "blad": pb.get("blad"),
                    "komunikat": "podawana jest mapa %s; ostatnie pobieranie nowej nie powiodło się: %s" % (opis.strip(), pb.get("blad") or "?")}
        if not wpis:
            return {"status": "UNKNOWN", "zrodlo": z, "dostepna": True,
                    "komunikat": "mapa %s jest podawana; nie wiem, czy jest najnowsza (katalog nie odpowiada albo nie ma w nim Polski)" % opis.strip()}
        if wpis.get("sha256") == o.get("sha256"):
            return {"status": "OK", "zrodlo": z, "dostepna": True, "komunikat": "%s, zgodna z katalogiem" % opis.strip()}
        return {"status": "DEGRADED", "zrodlo": z, "dostepna": True,
                "komunikat": "na Stacji %s, w katalogu jest inna (%s)%s" % (opis.strip(), wpis.get("data") or "?",
                                                                          "" if self.ust().get("mapaAuto", True) is not False else "; automatyczne pobieranie jest wyłączone")}

    def _d_serwer_map(self):
        z = "połączenie z portem serwera map"
        if not SERWER_MAP:
            return {"status": "DISABLED", "zrodlo": z, "komunikat": "serwer map dla kolegów nie jest uruchomiony"}
        import socket
        adres = SERWER_MAP[0] if SERWER_MAP[0] not in ("0.0.0.0", "") else "127.0.0.1"
        try:
            with socket.create_connection((adres, SERWER_MAP[1]), timeout=2):
                pass
        except OSError as e:
            return {"status": "ERROR", "zrodlo": z, "dostepna": False, "blad": e.strerror or "brak połączenia",
                    "komunikat": "port %d nie przyjmuje połączeń: koledzy nie wymienią kodu ani nie pobiorą mapy" % SERWER_MAP[1]}
        return {"status": "OK", "zrodlo": z, "dostepna": True,
                "komunikat": "port %d przyjmuje połączenia%s" % (SERWER_MAP[1], "" if self.ust().get("mapyUrlZew") else "; mapy idą z GitHuba, tędy tylko kody")}

    def _d_koledzy(self):
        z = "koledzy.json"
        with self.blokada_kolegow:
            lista = self._koledzy_czytaj()
        aktywni = sum(1 for k in lista if k.get("hash") and not k.get("odwolany"))
        czeka = sum(1 for k in lista if k.get("dodatek_odwolanie_oczekuje"))
        wspolny = sum(1 for k in lista if k.get("hash") and not k.get("odwolany") and not k.get("dodatek") and not k.get("dodatek_odwolany"))
        if czeka:
            return {"status": "DEGRADED", "zrodlo": z, "dostepna": True,
                    "komunikat": "odwołań kluczy tras, które nie dotarły jeszcze do dodatku: %d (Stacja ponawia co minutę)" % czeka}
        return {"status": "OK", "zrodlo": z, "dostepna": True,
                "komunikat": "aktywnych kolegów: %d%s" % (aktywni, (", w tym ze starym wspólnym kluczem tras: %d" % wspolny) if wspolny else "")}

    def _d_ekipa(self):
        z = "zapytanie do serwisu Ekipy"
        if self.ust().get("ekipaAdmin"):
            try:
                _, t = self.ekipa("/v1/uwagi")
                n = len(json.loads(t).get("uwagi") or [])
            except BladApex as e:
                return {"status": "DEGRADED" if e.kod == 409 else "ERROR", "zrodlo": z, "komunikat": str(e), "blad": str(e), "dostepna": e.kod == 409}
            except (ValueError, AttributeError):
                return {"status": "DEGRADED", "zrodlo": z, "dostepna": True, "blad": "zła odpowiedź",
                        "komunikat": "serwis odpowiada, ale lista uwag ma nieoczekiwany kształt"}
            return {"status": "OK", "zrodlo": z, "dostepna": True, "komunikat": "odpowiada i przyjmuje klucz administratora (uwag: %d)" % n}
        import socket
        host = EKIPA_URL.split("//")[-1].split("/")[0]
        try:
            with socket.create_connection((host.split(":")[0], int(host.split(":")[1]) if ":" in host else 80), timeout=3):
                pass
        except (OSError, ValueError) as e:
            return {"status": "ERROR", "zrodlo": "połączenie z portem Ekipy", "dostepna": False, "blad": getattr(e, "strerror", None) or "brak połączenia",
                    "komunikat": "serwis Ekipy nie przyjmuje połączeń"}
        return {"status": "UNKNOWN", "zrodlo": "połączenie z portem Ekipy", "dostepna": True,
                "komunikat": "port odpowiada, ale bez klucza administratora (sekcja Klucze) nie sprawdzę, czy serwis działa poprawnie"}

    def _d_dodatek(self):
        z = "zapytanie do dodatku (apex-para)"
        u = self.ust()
        adres, klucz = (u.get("dodatekUrl") or "").rstrip("/"), u.get("dodatekKlucz") or ""
        if not adres or not klucz:
            return {"status": "DISABLED", "zrodlo": z, "komunikat": "adres albo klucz dodatku nie są ustawione (trasy online dla kolegów wyłączone)"}
        try:
            kod, b = dodatek_http.zapytaj(adres, "/api/nav/apex-para", klucz, 5)
            if kod == 401:
                return {"status": "DEGRADED", "zrodlo": z, "dostepna": True, "blad": "HTTP 401", "komunikat": "dodatek odpowiada, ale odrzuca klucz ekranu"}
            if kod != 200:
                return {"status": "ERROR", "zrodlo": z, "dostepna": True, "blad": "HTTP %d" % kod,
                        "komunikat": "dodatek odpowiada błędem HTTP %d%s" % (kod, " (za stara wersja?)" if kod == 404 else "")}
            if not isinstance(json.loads(b), dict):
                raise ValueError
        except dodatek_http.Niepotwierdzony:
            return {"status": "ERROR", "zrodlo": z, "dostepna": True, "blad": "brak dowodu tożsamości", "komunikat": DODATEK_NIEPOTWIERDZONY}
        except OSError:
            return {"status": "ERROR", "zrodlo": z, "dostepna": False, "blad": "brak odpowiedzi", "komunikat": "dodatek nie odpowiada pod adresem w domu"}
        except ValueError:
            return {"status": "DEGRADED", "zrodlo": z, "dostepna": True, "blad": "zła odpowiedź", "komunikat": "dodatek odpowiada, ale nie JSON-em"}
        return {"status": "OK", "zrodlo": z, "dostepna": True, "komunikat": "odpowiada i przyjmuje klucz ekranu"}

    def _d_silnik(self):
        z = "manifest paczki w silniku map"
        m = self.mapa()
        if not m.get("ustawiona"):
            return {"status": "DISABLED", "zrodlo": z, "komunikat": "adres silnika map nie jest ustawiony"}
        if m.get("ok"):
            if not (isinstance(m.get("sha256"), str) and isinstance(m.get("bytes"), int)):
                return {"status": "DEGRADED", "zrodlo": z, "dostepna": True, "komunikat": "silnik odpowiada, ale manifest paczki jest niepełny"}
            return {"status": "OK", "zrodlo": z, "dostepna": True, "komunikat": "podaje paczkę z %s (%d MB)" % (m.get("built") or "?", m["bytes"] >> 20)}
        if "HTTP" in str(m.get("blad")):
            return {"status": "DEGRADED", "zrodlo": z, "dostepna": True, "blad": m.get("blad"), "komunikat": "silnik odpowiada, ale %s" % m.get("blad")}
        return {"status": "ERROR", "zrodlo": z, "dostepna": False, "blad": m.get("blad"), "komunikat": str(m.get("blad"))}

    def _d_klucz(self, pole, co):
        z = "ustawienia Stacji"
        if not self.ust().get(pole):
            return {"status": "DISABLED", "zrodlo": z, "komunikat": "brak klucza: %s wyłączone" % co}
        return {"status": "UNKNOWN", "zrodlo": z,
                "komunikat": "klucz jest ustawiony; jego poprawności Stacja nie sprawdza (każde zapytanie zużywa limit dostawcy)"}

    def _d_places(self):
        z = "ustawienia Stacji i dobowy licznik zapytań"
        u = self.ust()
        if not u.get("googlePlacesKey"):
            return {"status": "DISABLED", "zrodlo": z, "komunikat": "brak klucza Google Places: ceny paliw wyłączone"}
        n, limit = self.places_licznik(), int(u.get("placesLimitDobowy") or 200)
        if n >= limit:
            return {"status": "DEGRADED", "zrodlo": z, "komunikat": "dobowy limit zapytań wyczerpany (%d z %d): ceny paliw wrócą jutro" % (n, limit)}
        return {"status": "UNKNOWN", "zrodlo": z,
                "komunikat": "klucz jest ustawiony, dziś %d z %d zapytań; poprawności klucza Stacja nie sprawdza bez zapytania" % (n, limit)}


    # ---- kontakt tabletu
    def odnotuj_kontakt(self, h, ip):
        m = re.match(r"Apex/(\S+)", h.headers.get("User-Agent") or "")
        stary = self.kontakt or {}
        self.kontakt = {"ts": _teraz(), "ip": ip, "wersja": m.group(1)[:30] if m else None,
                        "sciezka": urlsplit(h.path).path[:60]}
        # na dysk tylko przy zmianie IP/wersji albo co minutę (nie przy każdym żądaniu aplikacji)
        if stary.get("ip") != ip or stary.get("wersja") != self.kontakt["wersja"] or time.time() - getattr(self, "_kontakt_zapis", 0) > 60:
            self._kontakt_zapis = time.time()
            _zapisz_json(os.path.join(self.kat, "kontakt.json"), self.kontakt)


class _BezPrzekierowan(urllib.request.HTTPRedirectHandler):
    """Otwieracz, który nie podąża za przekierowaniami (3xx wraca jako HTTPError)."""
    def redirect_request(self, *a, **k):
        return None


KATALOG_URL = "https://raw.githubusercontent.com/pbnz7nrwm4-hub/apex-pobieranie/main/katalog.json"
WERSJA_STACJI = None      # ustawia stacja.py (diagnostyka)
AKTUALIZACJA = None       # funkcja stanu aktualizatora z stacja.py
SERWER_MAP = None         # (adres, port) serwera map dla kolegów po starcie
AGENT_DOMYSLNY = "http://192.168.1.31:8091/apex-mapy"      # agent map na Macu Studio (ta sama strona, do której prowadzi przycisk „Budowa map (Mac)”)
MAPY_REGIONY = ["polska"]
# (pole formularza agenta, nazwa, grupa, czy agent już je obsługuje). Pola „nowe” to propozycja nazw dla buildera Maca
# (wybór Adriana 29.11); builder Maca przyjmuje je od PR 151 / lokalne-ai 41.
MAPY_WARSTWY = [
    ("poi_jedzenie", "Jedzenie (restauracje, kawiarnie, fast food)", "Miejsca", True),
    ("poi_noclegi", "Noclegi (hotele, pensjonaty)", "Miejsca", True),
    ("poi_widoki", "Punkty widokowe i piknik", "Miejsca", True),
    ("poi_ladowarki", "Ładowarki", "Miejsca", True),
    ("poi_moto", "Sklepy i warsztaty motocyklowe", "Miejsca", True),
    ("poi_parkingi", "Parkingi", "Miejsca", True),
    ("poi_swiatla", "Światła i fotoradary", "Drogi", True),
    ("paliwo_marka", "Marki stacji paliw", "Miejsca", True),
    ("parkingi_platne", "Parkingi płatne", "Miejsca", True),
    ("znaki_v2", "Znaki drogowe (wersja 2)", "Drogi", True),
    ("ciekawe", "Ciekawe miejsca", "Ciekawe", True),
    ("ciekawe_zamki", "Zamki", "Ciekawe", True),
    ("ciekawe_muzea", "Muzea", "Ciekawe", True),
    ("ciekawe_widoki", "Widoki", "Ciekawe", True),
    ("ciekawe_przyroda", "Przyroda", "Ciekawe", True),
    ("ciekawe_zabytki", "Zabytki", "Ciekawe", True),
    ("ciekawe_przelecze", "Przełęcze", "Ciekawe", True),
    ("drzewa", "Drzewa (punkty)", "Przyroda", True),
    ("szpalery", "Szpalery drzew", "Przyroda", True),
    ("szczyty", "Szczyty", "Przyroda", True),
    ("zrodla", "Źródła", "Przyroda", True),
    ("znaki_stop", "Znaki STOP i ustąp pierwszeństwa", "Drogi", True),
    ("przejazdy_kolejowe", "Przejazdy kolejowe", "Drogi", True),
    ("szlabany", "Szlabany, bramy i słupki (trasowanie)", "Drogi", True),
    ("tunele", "Tunele", "Drogi", True),
    ("brody", "Brody", "Drogi", True),
    ("promy", "Promy", "Drogi", True),
    ("limity", "Ograniczenia prędkości", "Drogi", True),
    ("pasy", "Pasy ruchu i pasy skrętu", "Drogi", True),
    ("gruntowe", "Drogi gruntowe i szuter", "Drogi", True),
    ("poi_bary", "Puby, bary i lodziarnie", "Miejsca", True),
    ("poi_postoj", "Toalety i woda pitna", "Miejsca", True),
    ("poi_uslugi", "Apteki, szpitale i bankomaty", "Miejsca", True),
    ("poi_kemping", "Pola namiotowe", "Miejsca", True),
    ("ciekawe_atrakcje", "Atrakcje i ruiny", "Ciekawe", True),
    ("ciekawe_krzyze", "Krzyże i kapliczki przydrożne", "Ciekawe", True),
]


def _klucz_kopii(nazwa):
    m = re.fullmatch(r"kopia-(\d{8}-\d{6})(?:-(\d+))?\.json", nazwa)
    return (m.group(1), int(m.group(2) or 1)) if m else ("", 0)


def otworz(katalog):
    global A
    A = Apex(katalog)
    return A


# ---------------------------------------------------------------- HTTP

CSP_STRONY = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
              "connect-src 'self'; worker-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'")


def naglowki_bezp(h, strona=False):
    """Nagłówki każdej odpowiedzi: przeglądarka nie zgaduje typu i nie wysyła adresu Stacji dalej; strona panelu nie ładuje niczego spoza Stacji."""
    h.send_header("X-Content-Type-Options", "nosniff")
    h.send_header("Referrer-Policy", "no-referrer")
    if strona:
        h.send_header("Content-Security-Policy", CSP_STRONY)


def _json(h, kod, d):
    t = json.dumps(d, ensure_ascii=False).encode()
    h.send_response(kod)
    h.send_header("Content-Type", "application/json; charset=utf-8")
    h.send_header("Content-Length", str(len(t)))
    h.send_header("Cache-Control", "no-store")
    naglowki_bezp(h)
    h.end_headers()
    h.wfile.write(t)


def obce_pochodzenie(h):
    """Żądanie zmieniające stan wysłane przez inną stronę WWW otwartą w przeglądarce operatora (CSRF): przeglądarka dopisuje wtedy
    nagłówek Origin z adresem tamtej strony. Aplikacja na tablecie i narzędzia bez przeglądarki nagłówka Origin nie wysyłają."""
    o = (h.headers.get("Origin") or "").strip()
    if not o:
        return False
    return o == "null" or urlsplit(o).netloc.lower() != (h.headers.get("Host") or "").strip().lower()


def _ip(h):
    return h.client_address[0]


def _lan(h):
    """Tylko sieć prywatna; ślad przekazania przez serwer pośredni (tunel, proxy) = odmowa."""
    if any(h.headers.get(x) for x in ("X-Forwarded-For", "Cf-Connecting-Ip", "Forwarded", "X-Real-Ip")):
        return False
    try:
        a = ipaddress.ip_address(_ip(h).split("%")[0])
    except ValueError:
        return False
    return a.is_private or a.is_loopback


def _plik(h, sciezka, typ, meta_bajty, nazwa=None):
    """Plik z obsługą Range: 200 / 206 / 416."""
    rozm = meta_bajty
    od, do, kod = 0, rozm - 1, 200
    r = h.headers.get("Range")
    if r:
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", r.strip())
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                od = int(m.group(1))
                do = int(m.group(2)) if m.group(2) else rozm - 1
            else:
                dl = int(m.group(2))
                od, do = max(0, rozm - dl), rozm - 1
            if od >= rozm or od > do:
                h.send_response(416)
                h.send_header("Content-Range", "bytes */%d" % rozm)
                h.send_header("Content-Length", "0")
                h.end_headers()
                return
            do = min(do, rozm - 1)
            kod = 206
    dl = do - od + 1
    h.send_response(kod)
    h.send_header("Content-Type", typ)
    h.send_header("Content-Length", str(dl))
    h.send_header("Accept-Ranges", "bytes")
    h.send_header("Cache-Control", "no-store")
    if kod == 206:
        h.send_header("Content-Range", "bytes %d-%d/%d" % (od, do, rozm))
    if nazwa:
        h.send_header("Content-Disposition", 'attachment; filename="%s"' % nazwa)
    naglowki_bezp(h)
    h.end_headers()
    duzy = A is not None and dl > (32 << 20)     # mapa albo APK: aktualizator nie restartuje Stacji w trakcie wysyłki
    if duzy:
        A._transfer(1)
    try:
        with open(sciezka, "rb") as f:
            f.seek(od)
            zostalo = dl
            while zostalo:
                b = f.read(min(256 << 10, zostalo))
                if not b:
                    break
                h.wfile.write(b)
                zostalo -= len(b)
    except (BrokenPipeError, ConnectionResetError):
        pass
    finally:
        if duzy:
            A._transfer(-1)


class _Licznik:
    """Nakładka na wfile: zlicza bajty wysłane koledze."""
    def __init__(self, w):
        self.w, self.n, self.naglowki = w, 0, True

    def write(self, b):
        if self.naglowki:      # pierwszy zapis = nagłówki odpowiedzi, nie dane mapy
            self.naglowki = False
        else:
            self.n += len(b)
        return self.w.write(b)

    def flush(self):
        return self.w.flush()


class _MapyH(BaseHTTPRequestHandler):
    """Osobny, malutki serwer tylko do pobierania map przez publiczny adres (Tailscale Funnel wskazuje na ten port, nie na Stację).
    Dwa adresy, nagłówek X-Klucz-Map = klucz kolegi (odwołalny); nic więcej ze Stacji tędy nie wychodzi."""
    server_version = "ApexMapy"
    timeout = 120   # bezczynne gniazdo nie trzyma wątku w nieskończoność
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):
        pass

    def do_HEAD(self):
        self.send_response(405)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        if A is None or urlsplit(self.path).path != "/m/join":
            return _json(self, 404, {"blad": "nie ma"})
        try:
            n = _dl(self)
            if n > 2048:
                self.close_connection = True
                return _json(self, 413, {"blad": "za duze"})
            d = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(d, dict):
                raise ValueError
        except (ValueError, OSError, BladApex, RecursionError):
            return _json(self, 400, {"blad": "zle dane"})
        try:
            return _json(self, 200, dict(A.kolega_wymien_kod(d.get("kod")), ok=True))
        except BladApex as e:
            return _json(self, e.kod, {"ok": False, "blad": str(e)})

    def do_GET(self):
        try:
            return self._get()
        except BladApex as e:
            return _json(self, e.kod if e.kod >= 500 else 503, {"blad": "serwer map chwilowo niedostępny"})
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _get(self):
        path = urlsplit(self.path).path
        if A is None or path not in ("/m/manifest.json", "/m/map.zip"):
            return _json(self, 404, {"blad": "nie ma"})
        if not A.ust().get("mapyUrlZew"):      # 1.4.13: bez „Adresu map dla kolegów” mapy nie wychodzą z domu (idą z GitHuba); publiczny serwer robi tylko /m/join
            return _json(self, 404, {"blad": "mapy nie są wystawiane z tej Stacji"})
        kid = A.kolega_znajdz(self.headers.get("X-Klucz-Map") or "")
        if not kid:
            return _json(self, 401, {"blad": "zły, odwołany albo brak klucza do map"})
        o = A.mapa_oferta()
        if not o:
            return _json(self, 404, {"blad": "brak mapy na Stacji"})
        if path == "/m/manifest.json":
            o = dict(o, url="/m/map.zip")
            A.kolega_odnotuj(kid, 0, False)
            return _json(self, 200, o)
        orig = self.wfile
        lic = _Licznik(orig)
        self.wfile = lic
        # pobranie liczymy od pierwszego bajtu (bez Range albo bytes=0-)
        r = (self.headers.get("Range") or "").replace(" ", "")
        try:
            _plik(self, os.path.join(A.mapa_kat, "map.zip"), "application/zip", o["bytes"])
        finally:
            self.wfile = orig
            A.kolega_odnotuj(kid, lic.n, r in ("", "bytes=0-"))


def uruchom_mapy(port=None, adres=None):
    """Serwer map dla kolegów. Domyślnie tylko 127.0.0.1:8992 (Funnel łączy się lokalnie; 8991 zajmuje Caddy, HTTPS Stacji w sieci domowej); STACJA_MAPY_PORT=0 wyłącza."""
    port = int(os.environ.get("STACJA_MAPY_PORT", "8992")) if port is None else port
    if not port:
        return None
    srv = ThreadingHTTPServer((adres or os.environ.get("STACJA_MAPY_ADRES", "127.0.0.1"), port), _MapyH)
    global SERWER_MAP
    SERWER_MAP = srv.server_address[:2]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def obsluz(h, metoda):
    """Wywoływane przez serwer Stacji dla ścieżek /api/nav/apex/… i /api/apex/…; zwraca True, gdy obsłużono."""
    u = urlsplit(h.path)
    path = u.path
    app = path.startswith("/api/nav/apex/")
    if not (app or path.startswith("/api/apex/")):
        return False
    if A is None:
        _json(h, 503, {"blad": "Apex niegotowy"})
        return True
    if not _lan(h):
        _json(h, 403, {"blad": "tylko sieć domowa"})
        return True
    if metoda != "GET" and not app and obce_pochodzenie(h):
        _json(h, 403, {"ok": False, "blad": "Żądanie z innej strony WWW zostało odrzucone."})
        return True
    try:
        (_app if app else _gui)(h, metoda, path, parse_qs(u.query))
    except BladApex as e:
        _odpowiedz_bledem(h, e.kod, str(e))
    except (BrokenPipeError, ConnectionResetError):
        pass
    except Exception as e:      # noqa: BLE001 – nieprzewidziany błąd nie zrywa połączenia i nie pokazuje szczegółów na zewnątrz
        blad_wewnetrzny(h, e)
    return True


def _odpowiedz_bledem(h, kod, tekst):
    try:
        _json(h, kod, {"ok": False, "blad": tekst})
    except (OSError, ValueError):
        pass


def blad_wewnetrzny(h, e):
    """Do dziennika usługi trafia typ wyjątku i miejsce w kodzie (bez treści wyjątku i bez danych żądania: mogłyby zawierać klucze).
    Klient dostaje 500 z ogólnym zdaniem; brak miejsca na dysku jest nazwany wprost."""
    try:
        gdzie = "".join(traceback.format_tb(e.__traceback__)[-3:])
        print("Stacja: błąd wewnętrzny %s przy %s %s\n%s" % (type(e).__name__, h.command, urlsplit(h.path).path[:80], gdzie), file=sys.stderr, flush=True)
    except Exception:      # noqa: BLE001
        pass
    if isinstance(e, OSError) and e.errno == 28:
        return _odpowiedz_bledem(h, 507, "Brak miejsca na dysku Stacji. Operacja nie została wykonana.")
    _odpowiedz_bledem(h, 500, "Błąd wewnętrzny Stacji. Operacja nie została wykonana (szczegóły w dzienniku usługi stacja).")


def _app(h, metoda, path, q):
    k = A.klucz_app()
    if metoda == "GET" and path == tozsamosc.SCIEZKA:      # 1.9.1 (SEC-02): bez klucza; Apex sprawdza, czy to na pewno ta Stacja
        return _json(h, *tozsamosc.odpowiedz(h.headers, (q.get("n") or [""])[0], lambda: [tozsamosc.skrot(k)] if k else []))
    podany = h.headers.get("X-Klucz") or ""
    if not k or not hmac.compare_digest(podany.encode(), k.encode()):
        return _json(h, 401, {"blad": "zły albo brak klucza"})
    A.odnotuj_kontakt(h, _ip(h))
    r = path[len("/api/nav/apex"):]
    if r.startswith("/app/") and not A.ust().get("apkAktywne"):
        return _json(h, 404, {"blad": "dystrybucja APK ze Stacji jest wyłączona (aktualizacje z apex-pobieranie)"})
    if metoda == "GET" and r == "/app/manifest.json":
        m = A.biezaca()
        if not m:
            return _json(h, 404, {"blad": "brak wgranej wersji"})
        return _json(h, 200, {x: m[x] for x in ("versionCode", "versionName", "bytes", "sha256")})
    if metoda == "GET" and r == "/app/apex.apk":
        m = A.biezaca()
        if not m:
            return _json(h, 404, {"blad": "brak wgranej wersji"})
        return _plik(h, os.path.join(A.wersje, str(m["versionCode"]), "apex.apk"),
                     "application/vnd.android.package-archive", m["bytes"])
    if metoda == "GET" and r == "/manifest.json":
        o = A.mapa_oferta()
        return _json(h, 200, o) if o else _json(h, 404, {"blad": "brak mapy na Stacji"})
    if metoda == "GET" and r == "/powiaty-manifest.json":
        o = A.powiaty_oferta()
        return _json(h, 200, o) if o else _json(h, 404, {"blad": "brak powiatów na Stacji"})
    if metoda == "GET" and r == "/powiaty.json":
        o = A.powiaty_oferta()
        if not o:
            return _json(h, 404, {"blad": "brak powiatów na Stacji"})
        return _plik(h, os.path.join(A.mapa_kat, "powiaty.json"), "application/json", o["bytes"])
    if metoda == "GET" and r == "/map.zip":
        o = A.mapa_oferta()
        if not o:
            return _json(h, 404, {"blad": "brak mapy na Stacji"})
        return _plik(h, os.path.join(A.mapa_kat, "map.zip"), "application/zip", o["bytes"])
    if metoda == "GET" and r == "/config":
        A.zapisz_zuzycie_app((q.get("z") or [""])[0])
        return _json(h, 200, {"tomtomKey": A.ust().get("tomtomKey") or "", "hereKey": A.ust().get("hereKey") or "",
                              "ustawienia": A.ustawienia_app(),
                              "paliwo": bool(A.ust().get("googlePlacesKey"))})
    if metoda == "POST" and r == "/kopia":
        return _json(h, 200, {"ok": True, "plik": A.zapisz_kopie(h)})
    if metoda == "GET" and r == "/kopia":
        p = A.kopia_sciezka()
        if not p:
            return _json(h, 404, {"blad": "brak kopii"})
        return _plik(h, p, "application/json", os.path.getsize(p))
    if metoda == "GET" and r == "/paliwo":
        return _json(h, 200, A.paliwo(*_wsp(q)))
    if metoda == "POST" and r == "/log":
        return _json(h, 200, {"ok": True, "plik": A.zapisz_dziennik(h, _ip(h))})
    if metoda == "POST" and r == "/route.ntr":
        return _json(h, 501, {"blad": "liczenie tras online jeszcze niedostępne"})
    return _json(h, 404, {"blad": "nie ma"})


def _podglad(h, r, q):
    if r == "map.pmtiles":
        d = A._paczka()
        return _plik_kawalek(h, d["zip"], d["kafle_od"], d["kafle_dl"])
    if r == "styl.json":
        # adresy kafli i czcionek wstawia przeglądarka (__TILES__, __GLYPHS__), bo zna swój adres Stacji
        t, info = A.podglad_styl(q.get("tryb", ["moto"])[0], q.get("noc", ["0"])[0] == "1")
        h.send_response(200)
        h.send_header("Content-Type", "application/json; charset=utf-8")
        h.send_header("Content-Length", str(len(t)))
        h.send_header("Cache-Control", "no-store")
        h.send_header("X-Paczka", json.dumps(info, ensure_ascii=True)[:300])
        h.end_headers()
        h.wfile.write(t)
        return
    if r == "info.json":
        d = A._paczka()
        return _json(h, 200, {"man": {x: d["man"].get(x) for x in ("region", "built", "release", "version")},
                              "kafle_bajty": d["kafle_dl"], "style": sorted(x for x in d["wpisy"] if re.fullmatch(r"style[\w.\-]*\.json", x))})
    dane = A.podglad_plik(r)
    typ = "image/png" if r.endswith(".png") else "application/json" if r.endswith(".json") else "application/x-protobuf"
    h.send_response(200)
    h.send_header("Content-Type", typ)
    h.send_header("Content-Length", str(len(dane)))
    h.send_header("Cache-Control", "max-age=3600")
    h.end_headers()
    h.wfile.write(dane)


def _plik_kawalek(h, sciezka, od0, rozm):
    """Fragment pliku (kafle wewnątrz map.zip) z obsługą Range, jak _plik."""
    od, do, kod = 0, rozm - 1, 200
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", (h.headers.get("Range") or "").strip())
    if m and (m.group(1) or m.group(2)):
        if m.group(1):
            od = int(m.group(1))
            do = min(int(m.group(2)) if m.group(2) else rozm - 1, rozm - 1)
        else:
            od, do = max(0, rozm - int(m.group(2))), rozm - 1
        if od >= rozm or od > do:
            h.send_response(416)
            h.send_header("Content-Range", "bytes */%d" % rozm)
            h.send_header("Content-Length", "0")
            h.end_headers()
            return
        kod = 206
    dl = do - od + 1
    h.send_response(kod)
    h.send_header("Content-Type", "application/octet-stream")
    h.send_header("Content-Length", str(dl))
    h.send_header("Accept-Ranges", "bytes")
    h.send_header("Cache-Control", "no-store")
    if kod == 206:
        h.send_header("Content-Range", "bytes %d-%d/%d" % (od, do, rozm))
    h.end_headers()
    try:
        with open(sciezka, "rb") as f:
            f.seek(od0 + od)
            zostalo = dl
            while zostalo:
                b = f.read(min(256 << 10, zostalo))
                if not b:
                    break
                h.wfile.write(b)
                zostalo -= len(b)
    except (BrokenPipeError, ConnectionResetError):
        pass


def _wsp(q):
    try:
        lat, lon = float(q.get("lat", [""])[0]), float(q.get("lon", [""])[0])
        r = float(q.get("r", ["5000"])[0])
    except ValueError:
        raise BladApex("Podaj lat, lon (i r w metrach).")
    if not all(math.isfinite(x) for x in (lat, lon, r)):
        raise BladApex("Podaj lat, lon (i r w metrach).")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise BladApex("Złe współrzędne.")
    return lat, lon, r


def _cialo(h, limit=65536):
    """Ciało żądania jako obiekt JSON. Puste = {}. Za duże = 413, urwane, niepoprawny JSON albo nie obiekt = 400
    (wcześniej zły JSON był po cichu traktowany jak puste żądanie)."""
    n = _dl(h)
    if n > limit:
        h.close_connection = True
        raise BladApex("Żądanie jest za duże.", 413)
    if not n:
        return {}
    dane = h.rfile.read(n)
    if len(dane) != n:
        raise BladApex("Żądanie urwane w trakcie wysyłania.")
    try:
        d = json.loads(dane)
    except (ValueError, RecursionError):
        raise BladApex("Żądanie nie jest poprawnym JSON-em.")
    if not isinstance(d, dict):
        raise BladApex("Żądanie musi być obiektem JSON.")
    return d


def _calkowita(d, klucz):
    v = d.get(klucz)
    if isinstance(v, bool) or not isinstance(v, int):
        raise BladApex("Pole „%s” musi być liczbą całkowitą." % klucz)
    return v


def _gui(h, metoda, path, q):
    r = path[len("/api/apex"):]
    ip = _ip(h)
    # bez sesji: stan minimalny, logowanie, pierwsze ustawienie PIN-u
    if metoda == "GET" and r == "/stan" and not A.sesja_ok(h):
        return _json(h, 200, {"zalogowany": False, "pin_ustawiony": A.pin_ustawiony()})
    if metoda == "POST" and r == "/login":
        return _json(h, 200, {"ok": True, "sesja": A.zaloguj(str(_cialo(h).get("pin") or ""), ip)})
    if metoda == "POST" and r == "/pin" and not A.pin_ustawiony():
        pin = str(_cialo(h).get("pin") or "")
        A.ustaw_pin(pin)
        return _json(h, 200, {"ok": True, "sesja": A.zaloguj(pin, ip)})
    if metoda == "POST" and r == "/wyloguj":
        A.wyloguj(h)
        return _json(h, 200, {"ok": True})
    # podgląd mapy: dane mapy nie są tajne, sieć domowa wystarcza (MapLibre pobiera kafle bez nagłówka sesji)
    if metoda == "GET" and r.startswith("/podglad/"):
        return _podglad(h, r[len("/podglad/"):], q)
    if not A.sesja_ok(h):
        return _json(h, 401, {"blad": "zaloguj się PIN-em"})
    if metoda == "GET" and r == "/stan":
        u = A.ust()
        b = A.biezaca()
        return _json(h, 200, {"zalogowany": True, "pin_ustawiony": True, "wersje": A.lista(),
                              "apk_aktywne": bool(u.get("apkAktywne")), "places_ustawiony": bool(u.get("googlePlacesKey")),
                              "places_limit": int(u.get("placesLimitDobowy") or 200), "kopie": A.kopie(),
                              "ekipa_ustawiona": bool(u.get("ekipaAdmin")), "mapa_url": u.get("mapaUrl") or "", "agent_map_url": u.get("agentMapUrl") or "", "dodatek_url": u.get("dodatekUrl") or "", "dodatek_url_zew": u.get("dodatekUrlZew") or "", "stacja_url_zew": u.get("stacjaUrlZew") or "", "mapy_url_zew": u.get("mapyUrlZew") or "",
                              "dodatek_klucz_ustawiony": bool(u.get("dodatekKlucz")), "agent_map_url_domyslny": AGENT_DOMYSLNY,
                              "biezaca": b["versionCode"] if b else None, "tomtom_ustawiony": bool(u.get("tomtomKey")), "here_ustawiony": bool(u.get("hereKey")),
                              "klucz_app_ustawiony": bool(u.get("kluczApp")), "kontakt": A.kontakt,
                              "dzienniki": A.dzienniki()})
    if metoda == "GET" and r == "/sekrety":
        u = A.ust()
        return _json(h, 200, {"tomtomKey": u.get("tomtomKey") or "", "hereKey": u.get("hereKey") or "", "kluczApp": u.get("kluczApp") or "",
                              "ekipaAdmin": u.get("ekipaAdmin") or "",
                              "googlePlacesKey": u.get("googlePlacesKey") or "",
                              "dodatekKlucz": u.get("dodatekKlucz") or ""})
    if metoda == "GET" and r == "/koledzy":
        return _json(h, 200, {"koledzy": A.koledzy(), "adres_map": A.ust().get("mapyUrlZew") or ""})
    if metoda == "POST" and r == "/koledzy-dodaj":
        kid, kod = A.kolega_dodaj(_cialo(h).get("imie"))
        return _json(h, 200, {"ok": True, "id": kid, "kod": kod})
    if metoda == "POST" and r == "/koledzy-odwolaj":
        imie, ostrz = A.kolega_odwolaj(str(_cialo(h).get("id") or ""))
        return _json(h, 200, {"ok": True, "imie": imie, "ostrzezenie": ostrz})
    if metoda == "GET" and r == "/uwagi":
        return _json(h, 200, {"uwagi": A.uwagi()})
    if metoda == "GET" and r == "/uslugi":
        return _json(h, 200, A.stan_uslug())
    if metoda == "GET" and r == "/diagnostyka":
        return _json(h, 200, A.diagnostyka(swieza=(q.get("teraz") or [""])[0] == "1"))
    if metoda == "GET" and r == "/ustawienia-app":
        return _json(h, 200, {"ustawienia": A.ustawienia_app()})
    if metoda == "POST" and r == "/ustawienia-app":
        A.zapisz_ustawienia_app(_cialo(h).get("ustawienia"))
        return _json(h, 200, {"ok": True})
    if metoda == "GET" and r == "/paliwo-test":
        return _json(h, 200, A.paliwo(*_wsp(q)))
    m = re.fullmatch(r"/kopia/(kopia-\d{8}-\d{6}(?:-\d+)?\.json)", r)
    if metoda == "GET" and m:
        p = A.kopia_sciezka(m.group(1))
        if not p:
            return _json(h, 404, {"blad": "nie ma"})
        return _plik(h, p, "application/json", os.path.getsize(p), m.group(1))
    if metoda == "GET" and r == "/agent-status":
        return _json(h, 200, A.agent_status())
    if metoda == "GET" and r == "/mapy":
        return _json(h, 200, A.mapy_stan())
    if metoda == "POST" and r == "/mapy-profil":
        d = _cialo(h)
        return _json(h, 200, {"ok": True, "odp": A.mapy_zapisz_profil(str(d.get("region") or ""), str(d.get("budynki") or ""), d.get("pola"))})
    if metoda == "POST" and r == "/mapy-akcja":
        d = _cialo(h)
        return _json(h, 200, {"ok": True, "odp": A.mapy_akcja(str(d.get("op") or ""), str(d.get("region") or ""), d.get("potwierdzam") is True)})
    if metoda == "POST" and r == "/mapy-polecenie":
        d = _cialo(h)
        return _json(h, 200, {"ok": True, "odp": A.mapy_polecenie(str(d.get("op") or ""), d)})
    if metoda == "POST" and r == "/mapa-pobierz":
        d = _cialo(h)
        region = str(d.get("region") or "polska")
        if region not in MAPY_REGIONY:
            return _json(h, 400, {"blad": "nieznany region"})
        if not A.blokada_mapy.acquire(blocking=False):
            return _json(h, 200, {"ok": True, "odp": "Pobieranie mapy już trwa."})
        A.blokada_mapy.release()
        def _t():
            try:
                A.mapa_pobierz(region, d.get("wymus") is True)
            except BladApex as e:
                A.pobieranie = dict(A.pobieranie, stan="blad", blad=str(e)[:240], czas=_teraz())
            try:
                A.powiaty_pobierz(d.get("wymus") is True)
                A.powiaty_blad = ""
            except BladApex as e:
                A.powiaty_blad = str(e)[:240]
        threading.Thread(target=_t, daemon=True).start()
        return _json(h, 200, {"ok": True, "odp": "Zlecono pobranie mapy z katalogu na Stację (stan niżej)."})
    if metoda == "GET" and r == "/mapa":
        return _json(h, 200, A.mapa())
    m = re.fullmatch(r"/uwaga-plik/([0-9]{10}-[0-9a-f]{8})/([0-3]\.(?:jpg|png))", r)
    if metoda == "GET" and m:
        typ, dane = A.ekipa("/v1/uwaga-plik", {"id": m.group(1), "plik": m.group(2)})
        h.send_response(200)
        h.send_header("Content-Type", "image/png" if m.group(2).endswith("png") else "image/jpeg")
        h.send_header("Content-Length", str(len(dane)))
        h.send_header("X-Content-Type-Options", "nosniff")
        h.end_headers()
        h.wfile.write(dane)
        return
    if metoda == "GET" and r == "/planer":
        return _json(h, 200, A.planer("ludzie"))
    m = re.fullmatch(r"/planer-(dodaj|link|cofnij|usun)", r)
    if metoda == "POST" and m:
        d = _cialo(h)
        return _json(h, 200, A.planer(m.group(1), {"imie": str(d.get("imie") or ""), "admin": d.get("admin") is True} if m.group(1) == "dodaj" else {"id": str(d.get("id") or "")}))
    if metoda == "POST" and r == "/uwaga-status":
        d = _cialo(h)
        A.uwaga_status(str(d.get("id") or ""), d.get("zalatwiona") is True)
        return _json(h, 200, {"ok": True})
    if metoda == "POST" and r == "/pin":
        d = _cialo(h)
        A.ustaw_pin(str(d.get("pin") or ""), str(d.get("stary") or ""), h.headers.get("X-Sesja"))
        return _json(h, 200, {"ok": True})
    if metoda == "POST" and r == "/wgraj":
        if not A.ust().get("apkAktywne"):
            raise BladApex("Dystrybucja APK ze Stacji jest wyłączona (aktualizacje idą z apex-pobieranie). Włącz ją w sekcji Klucze.", 409)
        def liczba(k):
            try:
                return int(q.get(k, [""])[0])
            except ValueError:
                return None
        A._transfer(1)
        try:
            meta = A.przyjmij(h, liczba("vc"), (q.get("vn", [""])[0] or "").strip()[:40], q.get("wymus", ["0"])[0] == "1")
        finally:
            A._transfer(-1)
        return _json(h, 200, {"ok": True, "wersja": meta})
    if metoda == "GET" and r == "/aplikacja-kolegow":
        return _json(h, 200, A.aplikacja_kolegow())
    if metoda == "POST" and r == "/aplikacja-opublikuj":
        d = _cialo(h)
        return _json(h, 200, {"ok": True, "odp": A.aplikacja_opublikuj(_calkowita(d, "versionCode"), str(d.get("sha256") or ""), d.get("potwierdz") is True)})
    if metoda == "POST" and r == "/biezaca":
        A.ustaw_biezaca(_calkowita(_cialo(h), "versionCode"))
        return _json(h, 200, {"ok": True})
    if metoda == "POST" and r == "/usun":
        d = _cialo(h)
        if d.get("potwierdz") is not True:
            raise BladApex("Brak potwierdzenia usunięcia.")
        A.usun(_calkowita(d, "versionCode"), d.get("wymus") is True)
        return _json(h, 200, {"ok": True})
    if metoda == "POST" and r == "/z-dodatku":
        return _json(h, 200, dict({"ok": True}, **A.z_dodatku()))
    if metoda == "POST" and r == "/ustawienia":
        with A.blokada_ust:
            return _zapisz_ustawienia(h, _cialo(h))
    m = re.fullmatch(r"/dziennik/(apex-[\w.\-]+\.(?:txt|zip))", r)
    if metoda == "GET" and m:
        return _dziennik(h, m, q)
    return _json(h, 404, {"blad": "nie ma"})


def _zapisz_ustawienia(h, d):
    u = A.ust()
    if "tomtomKey" in d:
        t = str(d["tomtomKey"]).strip()
        if len(t) > 200 or re.search(r"\s", t):
            raise BladApex("Klucz TomTom wygląda źle (spacje albo za długi).")
        u["tomtomKey"] = t
    if "hereKey" in d:
        t = str(d["hereKey"]).strip()
        if len(t) > 200 or re.search(r"\s", t):
            raise BladApex("Klucz HERE wygląda źle (spacje albo za długi).")
        u["hereKey"] = t
    if "kluczApp" in d:
        k = str(d["kluczApp"]).strip()
        if k == "generuj":
            k = secrets.token_urlsafe(24)
        if len(k) < 12 or len(k) > 200 or re.search(r"\s", k):
            raise BladApex("Klucz aplikacji: min. 12 znaków, bez spacji.")
        u["kluczApp"] = k
    if "ekipaAdmin" in d:
        e = str(d["ekipaAdmin"]).strip()
        if len(e) > 200 or re.search(r"\s", e):
            raise BladApex("Klucz Ekipy wygląda źle (spacje albo za długi).")
        u["ekipaAdmin"] = e
    if "googlePlacesKey" in d:
        g = str(d["googlePlacesKey"]).strip()
        if len(g) > 200 or re.search(r"\s", g):
            raise BladApex("Klucz Google Places wygląda źle (spacje albo za długi).")
        u["googlePlacesKey"] = g
    if "placesLimitDobowy" in d:
        try:
            n = int(d["placesLimitDobowy"])
        except (TypeError, ValueError):
            raise BladApex("Limit dobowy: liczba.")
        if not 1 <= n <= 5000:
            raise BladApex("Limit dobowy: 1–5000.")
        u["placesLimitDobowy"] = n
    if "dodatekUrl" in d:
        a = str(d["dodatekUrl"]).strip().rstrip("/")
        if a and not re.fullmatch(r"https?://[A-Za-z0-9.\-]+(:\d{1,5})?", a):
            raise BladApex("Adres dodatku HA: http://adres:port (bez ścieżki i hasła).")
        u["dodatekUrl"] = a
    # Adresy z internetu (np. tunel Cloudflare) do kodu QR dla jazdy poza domem: tylko https, bez ścieżki.
    for pole, nazwa in (("dodatekUrlZew", "Adres dodatku z internetu"), ("stacjaUrlZew", "Adres Stacji z internetu"),
                        ("mapyUrlZew", "Adres map z internetu (Funnel)")):
        if pole in d:
            a = str(d[pole]).strip().rstrip("/")
            if a and not re.fullmatch(r"https://[A-Za-z0-9.\-]+(:\d{1,5})?", a):
                raise BladApex(nazwa + ": https://adres (bez ścieżki i hasła).")
            u[pole] = a
    if "dodatekKlucz" in d:
        k = re.sub(r"\s+", "", str(d["dodatekKlucz"]))
        if len(k) > 200:
            raise BladApex("Klucz ekranu dodatku jest za długi (limit 200 znaków).")
        u["dodatekKlucz"] = k
    if "agentMapUrl" in d:
        a = str(d["agentMapUrl"]).strip()
        if a and not re.fullmatch(r"https?://[A-Za-z0-9.\-]+(:\d{1,5})?(/[A-Za-z0-9_./\-]*)?", a):
            raise BladApex("Adres agenta map: http://adres:port/ścieżka (bez hasła i parametrów).")
        u["agentMapUrl"] = a
    if "agentStatusUrl" in d:      # od 1.4.12 jeden adres agenta (agentMapUrl); stary adres statusu jest ignorowany i kasowany
        u.pop("agentStatusUrl", None)
    if "apkAktywne" in d:
        u["apkAktywne"] = d["apkAktywne"] is True
    if "mapaUrl" in d:
        a = str(d["mapaUrl"]).strip().rstrip("/")
        if a and not re.fullmatch(r"https?://[A-Za-z0-9.\-]+(:\d{1,5})?", a):
            raise BladApex("Adres silnika map: http://adres:port (bez ścieżki i hasła).")
        u["mapaUrl"] = a
    A.zapisz_ust(u)
    return _json(h, 200, {"ok": True})


def _dziennik(h, m, q):
    p = os.path.join(A.dz, m.group(1))
    if not os.path.isfile(p):
        return _json(h, 404, {"blad": "nie ma"})
    if q.get("claude") and p.endswith(".txt"):
        with open(p, "rb") as f:
            lin = f.read().decode("utf-8", "replace").splitlines()
        bledy = [x for x in lin if re.search(r"FATAL|Exception|\bERROR\b|\bE/|crash|ANR", x)]
        t = "Dziennik Apex %s: %d linii, błędów/wyjątków: %d.\n\nBłędy (pierwsze 25):\n%s\n\nOstatnie linie:\n" % (
            m.group(1), len(lin), len(bledy), "\n".join(bledy[:25]) or "(brak)")
        ogon = []
        zostalo = 9000 - len(t)
        for x in reversed(lin):
            zostalo -= len(x) + 1
            if zostalo < 0:
                break
            ogon.append(x)
        b = (t + "\n".join(reversed(ogon))).encode()
        h.send_response(200)
        h.send_header("Content-Type", "text/plain; charset=utf-8")
        h.send_header("Content-Length", str(len(b)))
        naglowki_bezp(h)
        h.end_headers()
        h.wfile.write(b)
        return
    if q.get("podglad") and p.endswith(".txt"):
        with open(p, "rb") as f:
            dane = f.read()
        t = dane[-PODGLAD_B:].decode("utf-8", "replace")
        if len(dane) > PODGLAD_B:
            t = "… (pokazuję końcówkę, %d KB od końca)\n" % (PODGLAD_B // 1024) + t
        b = t.encode()
        h.send_response(200)
        h.send_header("Content-Type", "text/plain; charset=utf-8")
        h.send_header("Content-Length", str(len(b)))
        naglowki_bezp(h)
        h.end_headers()
        h.wfile.write(b)
        return
    return _plik(h, p, "application/octet-stream", os.path.getsize(p), m.group(1))
