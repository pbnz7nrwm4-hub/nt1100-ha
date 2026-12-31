"""Zastępczy dodatek do testów Stacji: jak prawdziwy 1.8.9 daje dowód tożsamości i to samo wejście po TLS (tozsamosc.py)."""
import os
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "stacja"))
import tozsamosc        # noqa: E402

_KAT = tempfile.mkdtemp(prefix="dodatek-tls-")


def uruchom(klasa, klucz):
    """Serwer http z podaną klasą obsługi; `klucz` zna on naprawdę. Atrybuty: server_port, tls, jawne (X-Klucz widziane po zwykłym http).
    Wejście TLS trzymamy tu osobno: tozsamosc.WEJSCIE jest jedno na proces, a w teście należy do Stacji."""
    zapas = tozsamosc.WEJSCIE
    tls = tozsamosc.uruchom(klasa, _KAT, 0, "127.0.0.1")
    wejscie = tozsamosc.WEJSCIE
    tozsamosc.WEJSCIE = zapas

    class Http(klasa):
        def do_GET(h):
            u = urlsplit(h.path)
            if h.headers.get("X-Klucz"):
                h.server.jawne.append(h.path)
            if u.path != tozsamosc.SCIEZKA:
                return super().do_GET()
            import json
            n = (parse_qs(u.query).get("n") or [""])[0]
            b = json.dumps({"ok": True, "port": wejscie[0], "spki": wejscie[1],
                            "dowody": [tozsamosc.dowod(tozsamosc.skrot(klucz), n, *wejscie)]}).encode()
            h.send_response(200)
            h.send_header("Content-Length", str(len(b)))
            h.end_headers()
            h.wfile.write(b)

        def do_POST(h):
            if h.headers.get("X-Klucz"):
                h.server.jawne.append(h.path)
            return super().do_POST()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Http)
    srv.jawne = []
    srv.tls = tls
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    stop = srv.shutdown

    def shutdown():
        stop()
        srv.server_close()
        tls.shutdown()
        tls.server_close()
    srv.shutdown = shutdown
    return srv
