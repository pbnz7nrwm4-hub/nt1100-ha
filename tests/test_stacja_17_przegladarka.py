#!/usr/bin/env python3
"""Stacja 1.7: przepływ operatora w przeglądarce (Chromium przez Playwright) na prawdziwym serwerze Stacji w katalogu tymczasowym.
Bez Playwrighta test jest POMIJANY (skip) i tak trzeba go raportować: pominięty to nie zaliczony.
Uruchomienie: NODE_PATH=$(npm root -g) python3 tests/test_stacja_17_przegladarka.py"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_stacja_17 as T      # noqa: E402  (ta sama Stacja i atrapa agenta co w testach serwera)

SKRYPT = os.path.join(HERE, "stacja_demo", "operator17.js")


def jest_playwright():
    if not shutil.which("node"):
        return False
    return subprocess.run(["node", "-e", "require('playwright')"], capture_output=True).returncode == 0


@unittest.skipUnless(jest_playwright(), "brak node albo Playwrighta (NODE_PATH=$(npm root -g))")
class Operator(T.Podstawa):
    def test_przeplyw_operatora_390_i_1200(self):
        ag = self.z_agentem()
        t = self
        stan = {"posty": 0}
        odmowa = dict(T.GOTOWA, bramka_publikacji={"dozwolone": False, "powody": ["brak podpisu"]})
        AGENT = {"stary": {"status": "gotowa_do_publikacji", "region": "polska", "paczka": {"id": "polska", "sha256": T.SHA}},
                 "odmowa": odmowa, "gotowa": dict(T.GOTOWA), "martwy": ("kod", 500)}
        POST = {"odmowa": (409, "<p><b>Agent jest zajęty (trwa budowa).</b></p>", None),
                "wolno": (200, "<p><b>Zlecono: publikuj polska (stan odświeży się za chwilę).</b></p>", None)}
        prawdziwy_post = ag.srv.RequestHandlerClass.do_POST

        def wolny_post(h):
            stan["posty"] += 1
            time.sleep(1.2)                       # agent odpowiada powoli: jest czas na drugie kliknięcie
            prawdziwy_post(h)
        ag.srv.RequestHandlerClass.do_POST = wolny_post

        class Ster(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def _ok(h, d):
                c = json.dumps(d).encode()
                h.send_response(200)
                h.send_header("Content-Length", str(len(c)))
                h.end_headers()
                h.wfile.write(c)

            def do_GET(h):
                h._ok(stan)

            def do_POST(h):
                d = json.loads(h.rfile.read(int(h.headers.get("Content-Length") or 0)))
                if d.get("reset"):
                    ag.status = {"status": "bezczynny", "zmieniono": time.strftime("%Y-%m-%d %H:%M:%S")}
                    t.A.proby.clear()
                if d.get("odblokuj"):
                    t.A.proby.clear()
                if "agent" in d:
                    ag.status = AGENT[d["agent"]]
                if "post" in d:
                    ag.post = POST[d["post"]]
                if "licz" in d:
                    stan["posty"] = d["licz"]
                if d.get("wygas"):
                    for k in list(t.A.sesje):
                        t.A.sesje[k] = time.time() - 1
                h._ok({"ok": True})
        s = T.serwer(Ster)
        self.addCleanup(s.shutdown)
        w = subprocess.run(["node", SKRYPT, self.baza, "http://127.0.0.1:%d/" % s.server_port], capture_output=True, text=True, timeout=300)
        print(w.stdout[-4000:])
        self.assertEqual(0, w.returncode, (w.stdout + w.stderr)[-3000:])
        self.assertEqual(20, w.stdout.count("ok  "))        # 10 kroków na dwóch szerokościach (1200 i 390)
        self.assertNotIn("ZLE", w.stdout)


if __name__ == "__main__":
    unittest.main()
