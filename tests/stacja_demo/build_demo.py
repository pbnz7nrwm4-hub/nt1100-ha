#!/usr/bin/env python3
"""Buduje makietę Stacji: prawdziwy stacja/www/apex.html + podmienione fetch na dane przykładowe (fixtures.js). Jeden plik, bez sieci.
Użycie: python3 tests/stacja_demo/build_demo.py [plik_wyjściowy]"""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
sys.path.insert(0, os.path.join(ROOT, "stacja"))
import apex  # noqa: E402


def zbuduj():
    html = open(os.path.join(ROOT, "stacja", "www", "apex.html"), encoding="utf-8").read()
    qr = open(os.path.join(ROOT, "stacja", "www", "qrcode.js"), encoding="utf-8").read()
    fx = open(os.path.join(HERE, "fixtures.js"), encoding="utf-8").read().replace("__WARSTWY__", json.dumps(apex.MAPY_WARSTWY, ensure_ascii=False))
    znacznik = '<script src="/qrcode.js"></script>'
    assert html.count(znacznik) == 1
    html = html.replace(znacznik, "<script>" + qr.replace("</script", "<\\/script") + "</script>\n<script>" + fx + "</script>")
    assert html.count("<title>Stacja – Apex</title>") == 1
    return html.replace("<title>Stacja – Apex</title>", "<title>Stacja – MAKIETA (dane przykładowe)</title>")


if __name__ == "__main__":
    wyj = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "stacja-makieta.html")
    with open(wyj, "w", encoding="utf-8") as f:
        f.write(zbuduj())
    print(wyj)
