#!/usr/bin/env python3
"""Przygotowanie paczki mapy Apex do publicznej półki (wydania w repozytorium pobierania).

    apex-publikuj.py map.zip KATALOG_WYJSCIA --id polska --nazwa "Polska" --baza URL_WYDANIA [--czesc-mb 1900]

Tworzy w KATALOG_WYJSCIA pliki do wgrania jako zasoby wydania (apex-<id>-<data>.zip albo części .001, .002…,
każda poniżej limitu 2 GB na plik) oraz wpis-<id>.json: gotowy rekord do tablicy "mapy" w katalog.json
(bytes i sha256 całości, a przy podziale lista "czesci" w kolejności bajtów). Niczego nie wysyła.
"""
import hashlib
import json
import os
import sys
import time

BLOK = 4 << 20


def arg(name, default=""):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def przygotuj(src, out, ident, nazwa, baza, czesc=1900 << 20, data=None):
    data = data or time.strftime("%Y-%m-%d")
    size = os.path.getsize(src)
    os.makedirs(out, exist_ok=True)
    stem = "apex-%s-%s.zip" % (ident, data)
    baza = baza.rstrip("/") + "/"
    whole = hashlib.sha256()
    parts = []
    split = size > czesc
    with open(src, "rb") as f:
        index = 0
        while True:
            index += 1
            name = "%s.%03d" % (stem, index) if split else stem
            h, n = hashlib.sha256(), 0
            with open(os.path.join(out, name), "wb") as o:
                while n < czesc:
                    block = f.read(min(BLOK, czesc - n))
                    if not block:
                        break
                    o.write(block)
                    h.update(block)
                    whole.update(block)
                    n += len(block)
            if n == 0:
                os.remove(os.path.join(out, name))
                break
            parts.append({"url": baza + name, "bytes": n, "sha256": h.hexdigest()})
            if n < czesc:
                break
    # "url" jest wymagany przez aplikację także przy podziale (wtedy pobiera części, a adres całości jest tylko nazwą)
    entry = {"id": ident, "nazwa": nazwa, "data": data, "bytes": size, "sha256": whole.hexdigest(), "url": baza + stem}
    if split:
        entry["czesci"] = parts
    with open(os.path.join(out, "wpis-%s.json" % ident), "w", encoding="utf-8") as f:
        json.dump(entry, f, ensure_ascii=False, indent=2)
    return entry


def main():
    if len(sys.argv) < 3 or not arg("--id") or not arg("--baza"):
        print(__doc__)
        sys.exit(2)
    entry = przygotuj(sys.argv[1], sys.argv[2], arg("--id"), arg("--nazwa", arg("--id")), arg("--baza"),
                      int(arg("--czesc-mb", "1900")) << 20)
    print("apex: %s, %d B, części: %d" % (entry["id"], entry["bytes"], len(entry.get("czesci", [1]))))


if __name__ == "__main__":
    main()
