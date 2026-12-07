"""R8.2.1 C / F07-F08: availability without authorisation degradation while v2 is DELIBERATELY disabled.

Real listeners (server.Ingest over local TLS and plain HTTP), real Integration/WireService ledger on disk, real
legacy Nav files. The "restart" with enabled=false is a brand new Integration over the preserved ledger. Synthetic
data only, nothing leaves 127.0.0.1. Run: python3 -m unittest discover -s tests -p 'test_r821_disabled*'
"""
import hashlib
import http.client
import http.server
import importlib.util
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.join(HERE, "..", "nt1100_jazdy")
TMP = tempfile.mkdtemp(prefix="nt1100-r821-disabled-")
os.environ.update({
    "NT_SHARE": os.path.join(TMP, "share"), "NT_DATA": os.path.join(TMP, "data"),
    "NT_INGRESS_PEERS": "127.0.0.1", "NT_INGRESS_PORT": "0", "NT_INGEST_PORT": "0", "NT_WEATHER": "0",
    "SUPERVISOR_TOKEN": "", "NT_FIRMWARE": os.path.join(TMP, "fw"),
})
os.environ["no_proxy"] = os.environ.get("no_proxy", "") + ",127.0.0.1,localhost"
os.environ["NO_PROXY"] = os.environ["no_proxy"]
sys.path.insert(0, ADDON)
_spec = importlib.util.spec_from_file_location("server_r821_disabled", os.path.join(ADDON, "server.py"))
srv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(srv)
import nav  # noqa: E402
import navapi  # noqa: E402
from route_integrity import canonical, sha  # noqa: E402
from route_v2_integration import Integration  # noqa: E402

LINE = [(50.0, 19.0), (50.001, 19.001), (50.002, 19.002)]
PING = "/api/nav/ping"
DISABLED_MIN = {"ok": True, "api": 2, "v2_status": "disabled", "capabilities": []}
PRIVATE_KEYS = {"token", "dev", "dn", "device_id", "przesylka_token"}
CTX = {}


def setUpModule():
    for d in (srv.RIDES, srv.INCOMING, srv.CACHE, srv.DATA):
        os.makedirs(d, exist_ok=True)
    conf = Path(TMP, "tls.cnf")
    conf.write_text("[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=ext\n[dn]\nCN=localhost\n[ext]\nsubjectAltName=DNS:localhost\n")
    cert, key = Path(TMP, "cert.pem"), Path(TMP, "key.pem")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-config", str(conf),
                    "-keyout", str(key), "-out", str(cert)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    CTX.update(trust=ssl.create_default_context(cafile=str(cert)), server=ctx)
    navapi.SRV = srv
    CTX["tls"] = _serve(True)
    CTX["plain"] = _serve(False)


def _serve(tls):
    h = http.server.ThreadingHTTPServer(("127.0.0.1", 0), srv.Ingest)
    h.daemon_threads = True
    if tls:
        h.socket = CTX["server"].wrap_socket(h.socket, server_side=True)
    t = threading.Thread(target=h.serve_forever, daemon=True)
    t.start()
    return h, t


def tearDownModule():
    for k in ("tls", "plain"):
        h, t = CTX[k]
        h.shutdown()
        h.server_close()
        t.join()
    shutil.rmtree(TMP, ignore_errors=True)


def tree_sha(*roots):
    h = hashlib.sha256()
    for root in roots:
        for dp, dn, fn in sorted(os.walk(root)):
            dn.sort()
            for f in sorted(fn):
                p = os.path.join(dp, f)
                h.update(p.encode())
                h.update(Path(p).read_bytes())
    return h.hexdigest()


class Base(unittest.TestCase):
    counter = 0

    def setUp(self):
        Base.counter += 1
        self.root = os.path.join(TMP, "t%d" % Base.counter)
        self.share, self.data = os.path.join(self.root, "share"), os.path.join(self.root, "data")
        os.makedirs(self.share)
        os.makedirs(self.data)
        self.key = srv.screen_key()
        self.A = {"X-Klucz": self.key}
        self.legacy = "tablet-r821-%d" % Base.counter
        self.write_cfg({"enabled": True, "saved_routes_enabled": True,
                        "owner_secret_sha256": sha(b"x" * 43)})
        self.boot()
        # legacy enrolment, then a normal bound device, a test device and an unbound v2 device
        self.http("plain", "GET", PING + "?dev=" + self.legacy + "&dn=Tablet", self.A)
        self.http("plain", "GET", PING + "?dev=other-legacy-1", self.A)
        out = self.i.issue(self.legacy)
        self.dev, self.token = out["device_id"], out["token"]
        self.save_grant(self.dev)
        t = self.i.service.saved.issue_test(canonical({"request_id": str(uuid.uuid4()), "label": "test"}))
        self.test_dev, self.test_token = t["device_id"], t["token"]
        self.unbound_dev, self.unbound_token = self.i.service.owner_issue()
        # a route, a current route and a pending parcel that a read-only ping must neither consume nor reveal
        rid = self.nv.store_route(self.nv.build_route(LINE, "Dom", "gpx", variant="szybko", with_weather=False), True, zapisana=True)
        self.nv.note_current(rid)
        self.rid = rid
        self.nv.save_state(przesylki={"other-legacy-1": {"rid": rid, "stan": "czeka", "t": int(time.time())}})
        self.close_integration()

    def tearDown(self):
        self.close_integration()

    # ---- process lifecycle
    def write_cfg(self, cfg):
        p = Path(self.data, "apex-route-v2.json")
        if p.exists():
            p.chmod(0o600)
        p.write_bytes(canonical(cfg))
        p.chmod(0o600)

    def boot(self):
        navapi.SRV = srv
        navapi.PREVIEW_IDS.clear()
        navapi.PLANS.clear()
        navapi.NAV = self.nv = nav.Nav(self.share, self.data, lambda: {}, srv.log)
        navapi.P1 = self.i = Integration(self.nv, self.data, nav.pack_ntr, srv.log)
        return self.i

    def close_integration(self):
        i = getattr(self, "i", None)
        if i is not None:
            i.close()
        navapi.P1 = None
        self.i = None

    def disable(self, **cfg):
        self.close_integration()
        self.write_cfg(dict({"enabled": False}, **cfg))
        return self.boot()

    def save_grant(self, dev):
        self.i.service.saved.save_grant(canonical({"device_id": dev, "enabled": True, "request_id": str(uuid.uuid4())}))

    # ---- HTTP
    def conn(self, which):
        h, _ = CTX[which]
        if which == "tls":
            return http.client.HTTPSConnection("localhost", h.server_port, context=CTX["trust"], timeout=10)
        return http.client.HTTPConnection("127.0.0.1", h.server_port, timeout=10)

    def http(self, which, method, path, headers=None, body=None, extra=()):
        c = self.conn(which)
        try:
            c.putrequest(method, path, skip_accept_encoding=True)
            for k, v in list((headers or {}).items()) + list(extra):
                c.putheader(k, v)
            if body is not None:
                body = canonical(body) if isinstance(body, dict) else body
                c.putheader("Content-Type", "application/json")
                c.putheader("Content-Length", str(len(body)))
            c.endheaders(body)
            r = c.getresponse()
            raw = r.read()
            try:
                return r.status, json.loads(raw)
            except ValueError:
                return r.status, raw
        finally:
            c.close()

    def bearer(self, token=None):
        return {"Authorization": "Bearer " + (token or self.token)}

    def dual(self, path=None, **kw):
        return self.http("tls", "GET", path or PING + "?dev=" + self.legacy + "&dn=Spoof&lat=50.5&lon=19.5",
                         dict(self.bearer(), **self.A), **kw)

    def snapshot(self):
        return (tree_sha(self.share, self.data), self.nv.index(), json.dumps(self.nv.state, sort_keys=True))


class DisabledHealthy(Base):
    def test_F07_dual_credential_read_only_ping(self):
        self.disable()
        time.sleep(1.1)                                                       # any t_seen/t write would now differ
        before = self.snapshot()
        ledger_before = Path(self.data, "apex-route-v2", "ledger.json").read_bytes()
        c, j = self.dual()
        self.assertEqual(c, 200, j)
        # the explicit contract for the client
        self.assertEqual((j["v2_status"], j["capabilities"], j["ok"], j["api"]), ("disabled", [], True, 2))
        self.assertIsNone(j["przesylka"])                                    # no parcel, not even for the bound device
        self.assertEqual(j["route"]["id"], self.rid)                         # the existing authorised legacy reads
        self.assertEqual([x["id"] for x in j["routes"]], [self.rid])
        self.assertFalse(PRIVATE_KEYS & set(j), j)                           # no token / dev / dn echo
        flat = json.dumps(j)
        for secret in (self.token, self.key, self.dev, self.legacy, "Spoof"):
            self.assertNotIn(secret, flat)
        for k in ("dev_seen", "v2", "deliveries", "delivery", "saved", "identity", "server_id"):
            self.assertNotIn(k, j)
        # zero side effects: index, state (no note_screen/dev_seen/parcel), ledger, every file on disk
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(Path(self.data, "apex-route-v2", "ledger.json").read_bytes(), ledger_before)
        self.assertNotIn("Spoof", json.dumps(self.nv.state))
        # repeated pings stay read-only; a position/dn in the query is ignored
        c, j2 = self.dual(PING + "?dev=other-legacy-1&dn=X&lat=1&lon=2&k=ekran5&route=7&ver=1&bat=50")
        self.assertEqual(c, 200)
        self.assertEqual(self.snapshot(), before)
        self.assertIn("offline", j2)                                          # ekran5 reads are still served (pure)

    def test_F07_bound_legacy_mutation_still_409(self):
        self.disable()
        before = self.snapshot()
        for path, body in (("/api/nav/jazda", {"dev": self.legacy, "id": self.rid, "zrodlo": "apex"}),
                           ("/api/nav/jazda", {"dev": self.legacy, "stan": "koniec"}),
                           ("/api/nav/jazda/trasa", {"dev": self.legacy, "pts": [[50.0, 19.0], [50.002, 19.002]]})):
            for tls in ("tls", "plain"):
                c, j = self.http(tls, "POST", path, self.A, body)
                self.assertEqual((c, j.get("code")), (409, "v2_session_required"), (path, tls, j))
        self.assertEqual(self.snapshot(), before)
        # a valid Bearer ping in between changes nothing about that
        self.assertEqual(self.dual()[0], 200)
        c, j = self.http("tls", "POST", "/api/nav/jazda", self.A, {"dev": self.legacy, "id": self.rid, "zrodlo": "apex"})
        self.assertEqual((c, j.get("code")), (409, "v2_session_required"))
        self.assertEqual(self.snapshot(), before)
        # the binding is NOT lifted by the flag
        with self.i.service.ledger.lock:
            self.assertEqual(self.i.service._load()["legacy_bindings"][self.legacy], self.dev)

    def test_F07_unbound_and_test_bearer_get_only_minimal_status(self):
        self.disable()
        before = self.snapshot()
        for token in (self.unbound_token, self.test_token):
            for extra in ({}, self.A):                                       # even WITH a valid legacy admin key
                c, j = self.http("tls", "GET", PING + "?dev=" + self.legacy, dict(self.bearer(token), **extra))
                self.assertEqual((c, j), (200, DISABLED_MIN))
        # a normal bound Bearer WITHOUT any legacy credential is also only the minimal status
        c, j = self.http("tls", "GET", PING + "?dev=" + self.legacy, self.bearer())
        self.assertEqual((c, j), (200, DISABLED_MIN))
        self.assertEqual(self.snapshot(), before)

    def test_F08_untrusted_transport_is_refused(self):
        self.disable()
        before = self.snapshot()
        c, j = self.http("plain", "GET", PING, dict(self.bearer(), **self.A))
        self.assertEqual(c, 403)
        self.assertNotIn("route", j)
        # a client-supplied "https" claim is not trust
        c, j = self.http("plain", "GET", PING, dict(self.bearer(), **self.A), extra=[("X-Forwarded-Proto", "https")])
        self.assertEqual(c, 403)
        self.assertEqual(self.snapshot(), before)

    def test_F08_bad_credentials_are_refused_without_fallback(self):
        self.disable()
        before = self.snapshot()
        bad = "A" * 43
        for headers, want in ((dict(self.bearer(bad), **self.A), 401),                    # unknown bearer
                              ({"Authorization": "Bearer short", **self.A}, 401),          # malformed bearer
                              ({"Authorization": "Basic x", **self.A}, 401),
                              (dict(self.bearer(), **{"X-Klucz": "zly-klucz"}), 403),      # valid bearer, wrong legacy key
                              ):
            c, j = self.http("tls", "GET", PING + "?dev=" + self.legacy, headers)
            self.assertEqual(c, want, (headers, j))
            self.assertFalse({"route", "routes", "przesylka", "capabilities"} & set(j), j)   # no silent downgrade body
        # a colleague key is not the administrator credential
        c, j = self.http("plain", "POST", "/api/nav/kolega-dodaj", self.A, {"id": "ab12cd34ef", "hash": hashlib.sha256(b"kolega-key-r821").hexdigest()})
        self.assertEqual(c, 200, j)
        c, j = self.http("tls", "GET", PING + "?dev=" + self.legacy, dict(self.bearer(), **{"X-Klucz": "kolega-key-r821"}))
        self.assertEqual(c, 403)
        self.assertNotIn("route", j)
        # ambiguous headers
        before = self.snapshot()
        c, _ = self.http("tls", "GET", PING, self.bearer(), extra=[("Authorization", "Bearer " + self.unbound_token)])
        self.assertEqual(c, 401)
        c, _ = self.http("tls", "GET", PING, self.bearer(), extra=[("X-Klucz", self.key), ("X-Klucz", self.key)])
        self.assertEqual(c, 400)
        c, _ = self.http("tls", "GET", PING + "?klucz=" + self.key, dict(self.bearer(), **self.A))
        self.assertEqual(c, 400)
        c, _ = self.http("tls", "GET", PING, self.bearer(), extra=[("Transfer-Encoding", "chunked")])
        self.assertEqual(c, 400)
        self.assertEqual(self.snapshot(), before)

    def test_F08_revoked_device_is_refused(self):
        self.boot()
        self.i.service.owner_revoke(self.dev)
        self.disable()
        c, j = self.dual()
        self.assertEqual(c, 401)
        self.assertNotIn("route", j)

    def test_F08_old_clients_without_bearer_keep_the_old_function(self):
        self.disable()
        c, j = self.http("plain", "GET", PING + "?dev=old-legacy-9&dn=Stary", self.A)
        self.assertEqual(c, 200)
        self.assertEqual(j["route"]["id"], self.rid)
        self.assertNotIn("v2_status", j)                                      # a Bearer-less client sees the pre-R8.2.1 body
        self.assertIn("old-legacy-9", self.nv.state["urzadzenia"])           # and still registers exactly as before

    def test_F08_fault_and_invalid_configuration_stay_503(self):
        # corrupt ledger
        self.disable()
        Path(self.data, "apex-route-v2", "ledger.json").write_bytes(b"{")
        c, j = self.dual()
        self.assertEqual((c, j.get("code")), (503, "ledger_unavailable"))
        self.assertNotIn("route", j)
        # invalid configuration (not a deliberate disable)
        self.close_integration()
        p = Path(self.data, "apex-route-v2.json")
        p.chmod(0o600)
        p.write_bytes(b'{"enabled":"nie"}')
        self.boot()
        self.assertTrue(self.i.fault)
        c, j = self.dual()
        self.assertEqual((c, j.get("code")), (503, "v2_unavailable"))
        # unsafe permissions on the config file
        self.close_integration()
        p.write_bytes(canonical({"enabled": False}))
        p.chmod(0o644)
        self.boot()
        self.assertTrue(self.i.fault)
        c, j = self.dual()
        self.assertEqual(c, 503)
        p.chmod(0o600)

    def test_F08_no_ledger_at_all_stays_503(self):
        self.close_integration()
        shutil.rmtree(Path(self.data, "apex-route-v2"))
        self.write_cfg({"enabled": False})
        self.boot()
        self.assertIsNone(self.i.service)
        c, j = self.dual()
        self.assertEqual((c, j.get("code")), (503, "v2_unavailable"))

    def test_F08_online_test_profile_has_zero_legacy_effects(self):
        self.disable()
        before = self.snapshot()
        for body in ({"dev": self.test_dev, "id": self.rid, "zrodlo": "apex", "dn": "T"},
                     {"dev": self.test_dev, "pts": [[50.0, 19.0], [50.002, 19.002]]}):
            path = "/api/nav/jazda/trasa" if "pts" in body else "/api/nav/jazda"
            c, j = self.http("tls", "POST", path, self.A, body)
            self.assertEqual(c, 409, j)
        c, j = self.http("tls", "GET", PING + "?dev=" + self.test_dev + "&dn=Online", dict(self.bearer(self.test_token), **self.A))
        self.assertEqual((c, j), (200, DISABLED_MIN))
        self.assertNotIn(self.test_dev, self.nv.state.get("urzadzenia", {}))
        self.assertEqual(self.snapshot(), before)

    def test_F08_v2_endpoints_and_writes_stay_refused_when_disabled(self):
        self.disable()
        before = self.snapshot()
        bt = self.bearer()
        for method, path, body in (("GET", "/api/nav/v2/saved-routes", None), ("GET", "/api/nav/v2/identity", None),
                                   ("GET", "/api/nav/v2/delivery", None), ("GET", "/api/nav/v2/ride/state", None),
                                   ("PUT", "/api/nav/v2/saved-route/" + str(uuid.uuid4()), b"{}"),
                                   ("POST", "/api/nav/v2/ride/event", {"x": 1})):
            c, j = self.http("tls", method, path, bt, body)
            self.assertEqual((c, j.get("code")), (503, "v2_unavailable"), (method, path, j))
        self.assertEqual(self.snapshot(), before)

    def test_reenable_on_preserved_state(self):
        self.disable()
        self.assertEqual(self.dual()[0], 200)
        self.close_integration()
        self.write_cfg({"enabled": True, "saved_routes_enabled": True, "owner_secret_sha256": sha(b"x" * 43)})
        self.boot()
        self.assertTrue(self.i.enabled)
        c, j = self.dual()
        self.assertEqual(c, 200, j)
        self.assertNotIn("v2_status", j)
        self.assertIn("delivery_revision_v1", j["capabilities"])              # same token, same binding, capabilities back
        self.assertIn("saved_route_v1", j["capabilities"])                   # grant survived the disable
        self.assertIsNone(j["przesylka"])                                     # never offered through both channels
        c, j = self.http("tls", "POST", "/api/nav/jazda", self.A, {"dev": self.legacy, "id": self.rid, "zrodlo": "apex"})
        self.assertEqual((c, j.get("code")), (409, "v2_session_required"))


class MutationGuard(Base):
    def test_disabled_ping_does_not_open_legacy_mutation_even_via_helper(self):
        """If the read-only helper ever called the legacy bookkeeping (dev_seen/note_screen) the state would change."""
        self.disable()
        before = self.snapshot()
        calls = []
        orig = (navapi.dev_seen, navapi.note_screen, navapi.jazda_set)
        navapi.dev_seen = lambda *a, **k: calls.append("dev_seen")
        navapi.note_screen = lambda *a, **k: calls.append("note_screen")
        navapi.jazda_set = lambda *a, **k: calls.append("jazda_set")
        try:
            self.assertEqual(self.dual()[0], 200)
        finally:
            navapi.dev_seen, navapi.note_screen, navapi.jazda_set = orig
        self.assertEqual(calls, [])
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
