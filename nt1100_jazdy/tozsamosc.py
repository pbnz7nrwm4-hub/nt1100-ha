"""Szyfrowane wejście w sieci domowej i dowód tożsamości serwera (audyt bezpieczeństwa SEC-02, 31.12.2026).

Po co: Apex miał w ustawieniach adres http://192.168.1.x i wysyłał pod niego klucz (X-Klucz). W obcej sieci z tą samą numeracją klucz
dostawało obce urządzenie, a w domu szedł otwartym tekstem. Teraz przed wysłaniem klucza Apex pyta otwartym http:

    GET /api/nav/apex/tozsamosc?n=<32 znaki hex>   ->   {"port": 8993, "spki": "<sha256 klucza publicznego>", "dowody": ["<hmac>", …]}

Dowód = HMAC-SHA256(K, "apex-tozsamosc/1\\n" + n + "\\n" + port + "\\n" + spki), gdzie K = SHA-256 klucza dostępu zapisany szesnastkowo.
Umie go policzyć tylko ten, kto zna klucz, a klucz nie wychodzi. Potem Apex łączy się już tylko po TLS na `port` i przyjmuje wyłącznie
certyfikat z kluczem `spki`. Przekazanie dowodu przez obcy komputer nic mu nie daje: nie ma klucza prywatnego certyfikatu.

Ten sam plik leży w `stacja/` i w `nt1100_jazdy/` (pilnuje tests/test_tozsamosc.py). Tylko biblioteka standardowa i program `openssl`.
"""
import base64
import hashlib
import hmac
import os
import re
import ssl
import subprocess
import threading
from http.server import ThreadingHTTPServer

SCIEZKA = "/api/nav/apex/tozsamosc"
DNI = "7300"
# Ślad serwera pośredniego (tunel z internetu): stamtąd dowodu nie dajemy, żeby nikt nie zgadywał kluczy z zewnątrz.
POSREDNIK = ("X-Forwarded-For", "Cf-Connecting-Ip", "Forwarded", "X-Real-Ip")

WEJSCIE = None      # (port, spki) działającego wejścia TLS; None = nie wystartowało


def skrot(klucz):
    return hashlib.sha256(klucz.encode()).hexdigest()


def dowod(skrot_klucza, n, port, spki):
    return hmac.new(skrot_klucza.encode(), ("apex-tozsamosc/1\n%s\n%d\n%s" % (n, port, spki)).encode(), hashlib.sha256).hexdigest()


def odpowiedz(naglowki, zapytanie, skroty):
    """(kod HTTP, treść). `skroty`: funkcja zwracająca SHA-256 (hex) kluczy, które ten serwer przyjmuje."""
    if any(naglowki.get(x) for x in POSREDNIK):
        return 403, {"ok": False, "blad": "tylko sieć domowa"}
    if WEJSCIE is None:
        return 503, {"ok": False, "blad": "szyfrowane wejście nie działa"}
    if not re.fullmatch(r"[0-9a-f]{32}", zapytanie or ""):
        return 400, {"ok": False, "blad": "złe zapytanie"}
    port, spki = WEJSCIE
    return 200, {"ok": True, "port": port, "spki": spki, "dowody": [dowod(s, zapytanie, port, spki) for s in skroty() if s]}


def _openssl(*arg):
    return subprocess.run(("openssl",) + arg, check=True, capture_output=True, timeout=30).stdout


def certyfikat(katalog):
    """Klucz i certyfikat tego serwera: powstają raz i zostają (zmiana = Apex sam pyta o dowód jeszcze raz). Zwraca (plik, spki)."""
    os.makedirs(katalog, mode=0o700, exist_ok=True)
    plik = os.path.join(katalog, "wejscie.pem")
    if not os.path.exists(plik):
        nowy = plik + ".nowy"
        stara = os.umask(0o077)
        try:
            pem = _openssl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-sha256", "-days", DNI,
                           "-subj", "/CN=Apex w domu", "-utf8", "-keyout", "-", "-out", "-")
            with open(nowy, "wb") as f:
                f.write(pem)
            os.replace(nowy, plik)
        finally:
            os.umask(stara)
    publiczny = _openssl("x509", "-in", plik, "-noout", "-pubkey").decode()
    return plik, hashlib.sha256(base64.b64decode("".join(publiczny.strip().splitlines()[1:-1]))).hexdigest()


class _Serwer(ThreadingHTTPServer):
    daemon_threads = True

    def finish_request(self, request, client_address):
        # Uzgadnianie TLS w wątku połączenia i z limitem czasu: ktoś, kto się połączy i milczy, nie zatrzymuje innych.
        request.settimeout(10)
        try:
            s = self.tls.wrap_socket(request, server_side=True)
        except (OSError, ValueError):
            return
        try:
            s.settimeout(120)
            self.RequestHandlerClass(s, client_address, self)
        except (ssl.SSLError, ConnectionError, TimeoutError):
            pass
        finally:
            s.close()


def uruchom(obsluga, katalog, port, adres="0.0.0.0", port_dla_klienta=None):
    """Startuje wejście TLS; błąd nie zatrzymuje serwera (http działa dalej, Apex powie, że wejście nie działa). Zwraca serwer albo None."""
    global WEJSCIE
    WEJSCIE = None
    try:
        plik, spki = certyfikat(katalog)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(plik)
        srv = _Serwer((adres, port), obsluga)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        print("Szyfrowane wejście nie wystartowało: %s" % type(e).__name__, flush=True)
        return None
    srv.tls = ctx
    WEJSCIE = (port_dla_klienta or srv.server_address[1], spki)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
