"""Zapytania Stacji do dodatku NT1100 w Home Assistant, z kluczem (audyt N-03, 31.12.2026).

Klucz nie wychodzi po zwykłym http. Pod adresem http://… najpierw pytamy bez klucza o dowód tożsamości (tozsamosc.py), potem łączymy się
po TLS na podany port i sprawdzamy odcisk klucza publicznego, zanim wyślemy pierwszy bajt żądania. Brak dowodu = klucz zostaje w Stacji.
Adres https://… działa jak dotąd (zwykłe sprawdzanie certyfikatu). Przekierowań nie śledzimy w żadnym wariancie.
"""
import hashlib
import hmac
import http.client
import json
import re
import secrets
import ssl
from urllib.parse import urlsplit

import tozsamosc

LIMIT = 65536


class Niepotwierdzony(OSError):
    """Pod adresem coś odpowiada, ale nie udowodniło, że zna klucz. Klucz nie został wysłany."""


def _der(b, i):
    """(początek treści, koniec) elementu DER od pozycji i."""
    n = b[i + 1]
    i += 2
    if n & 0x80:
        ile = n & 0x7F
        n = int.from_bytes(b[i:i + ile], "big")
        i += ile
    if i + n > len(b):
        raise ValueError("ucięty certyfikat")
    return i, i + n


def spki_z_certyfikatu(der):
    """SHA-256 (hex) klucza publicznego (SubjectPublicKeyInfo) z certyfikatu X.509 w postaci DER."""
    try:
        i, _ = _der(der, 0)             # Certificate
        i, _ = _der(der, i)             # TBSCertificate
        if der[i] == 0xA0:              # wersja (jest od v2)
            i = _der(der, i)[1]
        for _ in range(5):              # numer, algorytm, wystawca, ważność, podmiot
            i = _der(der, i)[1]
        return hashlib.sha256(der[i:_der(der, i)[1]]).hexdigest()
    except IndexError:
        raise ValueError("ucięty certyfikat")


def _odpowiedz(c):
    r = c.getresponse()
    b = r.read(LIMIT + 1)
    if len(b) > LIMIT:
        raise ValueError("za długa odpowiedź")
    return r.status, b


def _wejscie(host, port, klucz, timeout):
    """Pyta (bez klucza) o dowód. Zwraca (port TLS, odcisk) albo Niepotwierdzony."""
    n = secrets.token_hex(16)
    c = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        c.request("GET", tozsamosc.SCIEZKA + "?n=" + n)
        kod, b = _odpowiedz(c)
    except http.client.HTTPException:
        raise Niepotwierdzony("zła odpowiedź")
    except ValueError:
        raise Niepotwierdzony("za długa odpowiedź")
    finally:
        c.close()
    try:
        d = json.loads(b) if kod == 200 else {}
        p, spki, dowody = d["port"], d["spki"], d["dowody"]
        if type(p) is int and 0 < p < 65536 and re.fullmatch(r"[0-9a-f]{64}", spki) and isinstance(dowody, list):
            moj = tozsamosc.dowod(tozsamosc.skrot(klucz), n, p, spki)
            if any(isinstance(x, str) and hmac.compare_digest(moj.encode(), x.encode()) for x in dowody):
                return p, spki
    except (ValueError, KeyError, TypeError):
        pass
    raise Niepotwierdzony("brak dowodu tożsamości")


def zapytaj(adres, sciezka, klucz, timeout, cialo=None):
    """GET albo (gdy `cialo`) POST JSON do dodatku z nagłówkiem X-Klucz. Zwraca (kod HTTP, bajty odpowiedzi).
    Błąd sieci = OSError, w tym Niepotwierdzony; odpowiedź nie do odczytania = ValueError."""
    u = urlsplit(adres.rstrip("/"))
    naglowki = {"X-Klucz": klucz}
    dane = None
    if cialo is not None:
        dane = json.dumps(cialo).encode()
        naglowki["Content-Type"] = "application/json"
    if u.scheme == "https":
        c = http.client.HTTPSConnection(u.hostname, u.port, timeout=timeout, context=ssl.create_default_context())
    elif u.scheme == "http":
        port, spki = _wejscie(u.hostname, u.port, klucz, timeout)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)      # certyfikat domowy: nie nazwa ani urząd, tylko przypięty klucz publiczny niżej
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        c = http.client.HTTPSConnection(u.hostname, port, timeout=timeout, context=ctx)
    else:
        raise ValueError("zły adres dodatku")
    try:
        c.connect()
        if u.scheme == "http" and not hmac.compare_digest(spki_z_certyfikatu(c.sock.getpeercert(True) or b""), spki):
            raise Niepotwierdzony("inny certyfikat niż w dowodzie")
        c.request("POST" if dane is not None else "GET", u.path + sciezka, body=dane, headers=naglowki)
        return _odpowiedz(c)
    except http.client.HTTPException as e:
        raise ValueError(type(e).__name__)
    finally:
        c.close()
