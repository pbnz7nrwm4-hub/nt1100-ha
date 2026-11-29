#!/usr/bin/env python3
"""Znacznik danych OSM: z jakiego pliku i z jakiego dnia zbudowano graf silnika tras albo paczkę mapy.

Ten sam znacznik trafia do manifestu mapy (klucz "osm") i do dane/graf-znacznik.json po imporcie grafu,
więc widać, czy silnik domowy i mapa na tablecie liczą na tych samych danych.

Użycie: znacznik.py PLIK.osm.pbf        -> JSON na wyjście
"""
import hashlib
import json
import os
import struct
import sys
import time
import zlib

KAWALEK = 4 << 20


def _varint(b, i):
    v = s = 0
    while True:
        x = b[i]
        i += 1
        v |= (x & 0x7F) << s
        if x < 0x80:
            return v, i
        s += 7


def _pola(b):
    """Pola wiadomości protobuf: (numer, wartość); wartość to int albo bytes."""
    i = 0
    while i < len(b):
        k, i = _varint(b, i)
        nr, typ = k >> 3, k & 7
        if typ == 0:
            v, i = _varint(b, i)
        elif typ == 2:
            n, i = _varint(b, i)
            v, i = b[i:i + n], i + n
        elif typ == 1:
            v, i = b[i:i + 8], i + 8
        elif typ == 5:
            v, i = b[i:i + 4], i + 4
        else:
            return
        yield nr, v


def data_osm(pbf):
    """Data danych z nagłówka PBF (osmosis_replication_timestamp) jako RRRR-MM-DDTGG:MM:SSZ albo None."""
    try:
        with open(pbf, "rb") as f:
            n = struct.unpack(">I", f.read(4))[0]
            if n > 65536:
                return None
            rozmiar, typ = 0, b""
            for nr, v in _pola(f.read(n)):
                if nr == 1:
                    typ = v
                elif nr == 3:
                    rozmiar = v
            if typ != b"OSMHeader" or not 0 < rozmiar < (32 << 20):
                return None
            dane = None
            for nr, v in _pola(f.read(rozmiar)):
                if nr == 1:
                    dane = v
                elif nr == 3:
                    dane = zlib.decompress(v)
            for nr, v in _pola(dane or b""):
                if nr == 32 and isinstance(v, int) and v > 0:
                    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(v))
    except (OSError, ValueError, IndexError, struct.error, zlib.error):
        pass
    return None


def odcisk(pbf):
    """Szybki odcisk pliku: rozmiar + początek + koniec (pełny skrót pliku Polski trwałby zbyt długo w kontenerze)."""
    n = os.path.getsize(pbf)
    h = hashlib.sha256(str(n).encode())
    with open(pbf, "rb") as f:
        h.update(f.read(KAWALEK))
        if n > 2 * KAWALEK:
            f.seek(n - KAWALEK)
            h.update(f.read(KAWALEK))
    return h.hexdigest()[:16]


def znacznik(pbf):
    return {"plik": os.path.basename(pbf), "bajty": os.path.getsize(pbf), "dane_z": data_osm(pbf), "odcisk": odcisk(pbf)}


def z_otoczenia(pbf):
    """Znacznik do manifestu mapy: z MAPA_OSM_ZNACZNIK (paczka z wycinka: znacznik pliku źródłowego), inaczej z pliku."""
    try:
        z = json.loads(os.environ.get("MAPA_OSM_ZNACZNIK") or "")
        if isinstance(z, dict) and z.get("odcisk"):
            return z
    except ValueError:
        pass
    return znacznik(pbf)


def zgodne(a, b):
    """True/False, gdy da się porównać; None, gdy któregoś znacznika brak."""
    if not (isinstance(a, dict) and isinstance(b, dict) and a.get("odcisk") and b.get("odcisk")):
        return None
    return a["odcisk"] == b["odcisk"]


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    print(json.dumps(znacznik(sys.argv[1])))
