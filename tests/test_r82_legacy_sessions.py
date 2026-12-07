"""R8.2 legacy ride session (capability legacy_ride_session_v1): rows L01-L07 of ACCEPTANCE.md.

Real add-on HTTP listener (server.Ingest), real Nav files, real session ledger on disk; the "process
restart" is a brand new Nav/Sessions object over the same directories. All fixtures are synthetic and
nothing leaves 127.0.0.1.  Run: python3 -m unittest discover -s tests -p 'test_r82_legacy*'
"""
import copy
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.join(HERE, "..", "nt1100_jazdy")
TMP = tempfile.mkdtemp(prefix="nt1100-r82-legacy-")
os.environ.update({
    "NT_SHARE": os.path.join(TMP, "share"), "NT_DATA": os.path.join(TMP, "data"),
    "NT_INGRESS_PEERS": "127.0.0.1", "NT_INGRESS_PORT": "0", "NT_INGEST_PORT": "0", "NT_WEATHER": "0",
    "SUPERVISOR_TOKEN": "", "NT_FIRMWARE": os.path.join(TMP, "fw"),
})
os.environ["no_proxy"] = os.environ.get("no_proxy", "") + ",127.0.0.1,localhost"
os.environ["NO_PROXY"] = os.environ["no_proxy"]
sys.path.insert(0, ADDON)
_spec = importlib.util.spec_from_file_location("server_r82_legacy", os.path.join(ADDON, "server.py"))
srv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(srv)
import legacy_ride_sessions as lrs  # noqa: E402
import nav  # noqa: E402
import navapi  # noqa: E402
from route_v2_integration import Integration  # noqa: E402
from route_integrity import canonical, sha  # noqa: E402

KEY = "klucz-r82"
DEV = "tablet-r82-0001"
LA = [[50.0, 19.0], [50.001, 19.001], [50.002, 19.002]]
LB = [[50.0, 19.0], [50.003, 19.001], [50.006, 19.002]]
LC = [[50.1, 19.1], [50.101, 19.101], [50.102, 19.102]]
A = {"X-Klucz": KEY}
REAL_TIME = time.time


class Crash(BaseException):
    """Simulated process death: not an Exception, so no handler in the code under test may swallow it."""


_EXCEPTHOOK = threading.excepthook


def _quiet_crash(args):
    if not (args.exc_type is not None and issubclass(args.exc_type, Crash)):
        _EXCEPTHOOK(args)


def setUpModule():
    threading.excepthook = _quiet_crash
    for d in (srv.RIDES, srv.INCOMING, srv.CACHE, srv.DATA):
        os.makedirs(d, exist_ok=True)
    with open(os.path.join(srv.DATA, "options.json"), "w") as f:
        json.dump({"klucz": KEY}, f)


def tearDownModule():
    threading.excepthook = _EXCEPTHOOK
    shutil.rmtree(TMP, ignore_errors=True)


class Base(unittest.TestCase):
    counter = 0

    @classmethod
    def setUpClass(cls):
        navapi.SRV = srv
        cls.ingest = srv.serve(0, srv.Ingest)
        cls.iu = "http://127.0.0.1:%d" % cls.ingest.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.ingest.shutdown()
        cls.ingest.server_close()

    def setUp(self):
        Base.counter += 1
        self.root = os.path.join(TMP, "t%d" % Base.counter)
        self.share, self.data = os.path.join(self.root, "share"), os.path.join(self.root, "data")
        os.makedirs(self.share)
        os.makedirs(self.data)
        navapi.SRV = srv
        navapi.P1 = None
        navapi.PREVIEW_IDS.clear()
        self.boot()
        self.flag(True)

    def boot(self):
        """(Re)start the 'process': new Nav + recovery before any request."""
        navapi.NAV = nav.Nav(self.share, self.data, lambda: {}, srv.log)
        self.sess = navapi.legacy_sessions()
        return self.sess

    def flag(self, on):
        p = Path(self.data) / "apex-route-v2.json"
        p.write_text(json.dumps({"enabled": False, "legacy_ride_session_enabled": bool(on)}))
        p.chmod(0o600)

    @property
    def nv(self):
        return navapi.NAV

    def post(self, path, body):
        r = urllib.request.Request(self.iu + path, json.dumps(body).encode(),
                                   {"Content-Type": "application/json", **A}, method="POST")
        try:
            with urllib.request.urlopen(r, timeout=20) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def get(self, path):
        r = urllib.request.Request(self.iu + path, headers=A)
        with urllib.request.urlopen(r, timeout=20) as resp:
            return resp.status, json.loads(resp.read())

    def line(self, sid, seq, pts, rq=None, dev=DEV, **kw):
        body = {"dev": dev, "name": kw.pop("name", "Trasa z Apex"), "zrodlo": kw.pop("zrodlo", "apex"), "pts": pts,
                "ride_session_id": sid, "ride_seq": seq, "request_id": rq or str(uuid.uuid4()),
                "lat": pts[0][0], "lon": pts[0][1]}
        body.update(kw)
        return self.post("/api/nav/jazda/trasa", body), body

    def ride(self, sid, seq, rid, rq=None, dev=DEV, **kw):
        body = {"dev": dev, "id": rid, "zrodlo": "apex", "lat": 50.0, "lon": 19.0,
                "ride_session_id": sid, "ride_seq": seq, "request_id": rq or str(uuid.uuid4())}
        body.update(kw)
        return self.post("/api/nav/jazda", body), body

    def end(self, sid, seq, rq=None, dev=DEV):
        body = {"dev": dev, "stan": "koniec", "ride_session_id": sid, "ride_seq": seq,
                "request_id": rq or str(uuid.uuid4())}
        return self.post("/api/nav/jazda", body), body

    def files(self):
        d = Path(self.nv.routes_dir)
        return {p.name: p.read_bytes() for p in sorted(d.iterdir())}

    def snapshot(self):
        """Everything a refused/replayed request must leave untouched."""
        d = Path(self.data) / "legacy_ride_sessions"
        return (copy.deepcopy(self.nv.state), self.nv.index(), self.files(),
                {p.name: p.read_bytes() for p in sorted(d.iterdir())})

    def crash_at(self, stage):
        def hook(s):
            if s == stage:
                raise Crash(stage)
        self.sess.hook = hook


class LegacyFlagAndLines(Base):
    def test_flag_off_is_r81_behaviour_and_no_capability(self):
        self.flag(False)
        sid = str(uuid.uuid4())
        (c, r), _ = self.line(sid, 1, LA)
        self.assertEqual(c, 200)
        self.assertEqual(set(r), {"ok", "id", "version"})                 # old answer unchanged, no echo
        self.assertFalse((Path(self.data) / "legacy_ride_sessions").exists())      # flag off: data dir untouched
        c, ping = self.get("/api/nav/ping?k=ekran5&dev=" + DEV)
        self.assertNotIn("capabilities", ping)

    def test_capability_only_with_flag_dev_and_authorised_ping(self):
        c, ping = self.get("/api/nav/ping?k=ekran5&dev=" + DEV)
        self.assertEqual(ping["capabilities"], ["legacy_ride_session_v1"])
        c, ping = self.get("/api/nav/ping?k=ekran5")
        self.assertNotIn("capabilities", ping)
        # unauthenticated/foreign key never learns it
        r = urllib.request.Request(self.iu + "/api/nav/ping?dev=" + DEV, headers={"X-Klucz": "zly"})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(r, timeout=10)
        self.assertEqual(cm.exception.code, 401)

    def test_L01_a_b_a_c_one_session_three_revisions_zero_saved(self):
        sid = str(uuid.uuid4())
        (c, a1), _ = self.line(sid, 1, LA)
        (c, b1), _ = self.line(sid, 2, LB, name="Inna nazwa")
        (c, a2), _ = self.line(sid, 3, LA, name="Jeszcze inna", zrodlo="apex2")   # name/source never key the line
        (c, c1), _ = self.line(sid, 4, LC)
        for r in (a1, b1, a2, c1):
            self.assertEqual((r["ok"], r["ride_session_id"]), (True, sid))
        self.assertEqual(a1["id"], a2["id"])
        self.assertEqual(a1["version"], a2["version"])
        self.assertEqual(len({a1["id"], b1["id"], c1["id"]}), 3)
        self.assertEqual(len(self.nv.index()["routes"]), 3)
        self.assertEqual(len(list(Path(self.nv.routes_dir).glob("*.ntr"))), 3)
        self.assertTrue(all(r["zapisana"] is False for r in self.nv.index()["routes"]))   # technical, not saved
        self.assertEqual(navapi.jazda(DEV)["rid"], c1["id"])
        hist = self.sess.history()
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["rids"], [a1["id"], b1["id"], c1["id"]])
        lib = self.nv.library_routes()
        self.assertEqual(len(lib["ride_history"]), 1)
        self.assertEqual(lib["sections"]["saved"], [])
        # return to B uses B's id again and does not create a file
        before = self.files()
        (c, b2), _ = self.line(sid, 5, LB)
        self.assertEqual(b2["id"], b1["id"])
        self.assertEqual(self.files(), before)
        # restart: mapping survives
        self.boot()
        (c, a3), _ = self.line(sid, 6, LA)
        self.assertEqual(a3["id"], a1["id"])
        self.assertEqual(len(self.nv.index()["routes"]), 3)

    def test_two_sessions_do_not_share_technical_revisions(self):
        s1, s2 = str(uuid.uuid4()), str(uuid.uuid4())
        (c, a), _ = self.line(s1, 1, LA)
        (c, b), _ = self.line(s2, 1, LA)            # same geometry, other session = other technical revision
        self.assertNotEqual(a["id"], b["id"])
        self.assertEqual(len(self.nv.index()["routes"]), 2)

    def test_monotonic_next_id_survives_restart(self):
        sid = str(uuid.uuid4())
        (c, a), _ = self.line(sid, 1, LA)
        ids = [a["id"]]
        for i, pts in enumerate((LB, LC), 2):
            self.boot()
            (c, r), _ = self.line(sid, i, pts)
            ids.append(r["id"])
        self.assertEqual(ids, sorted(ids))
        self.assertEqual(len(set(ids)), 3)


class LegacyCrashAndReplay(Base):
    def test_L02_timeout_after_store_before_receipt_then_replay_after_10_minutes(self):
        sid = str(uuid.uuid4())
        rq = str(uuid.uuid4())
        self.crash_at("effects")                   # files + index + effects done, receipt NOT yet written
        with self.assertRaises(Exception):          # the HTTP layer turns the BaseException into a dropped connection
            self.line(sid, 1, LA, rq=rq)
        rid_before = self.nv.index()["routes"][0]["id"]
        self.boot()                                 # restart: recovery runs before any new write
        self.assertEqual(len(self.nv.index()["routes"]), 1)
        self.assertIsNone(self.sess.sessions[(DEV, sid)]["pending"])
        later = time.time() + 11 * 60
        with mock.patch("time.time", lambda: later):
            (c, r), body = self.line(sid, 1, LA, rq=rq)    # client replays the SAME frozen request
        self.assertEqual(c, 200)
        self.assertEqual(r["id"], rid_before)
        self.assertEqual(len(self.nv.index()["routes"]), 1)
        self.assertEqual(len(list(Path(self.nv.routes_dir).glob("*"))), 2)   # one json + one ntr, nothing else

    def test_L02_replay_returns_stored_result_without_side_effects(self):
        sid = str(uuid.uuid4())
        (c, first), body = self.line(sid, 1, LA)
        (c, other), _ = self.line(sid, 2, LB)
        self.post("/api/nav/jazda", {"dev": DEV, "stan": "koniec", "ride_session_id": sid, "ride_seq": 3,
                                      "request_id": str(uuid.uuid4())})
        self.assertIsNone(navapi.jazda(DEV))
        snap = self.snapshot()
        devs_before = copy.deepcopy(self.nv.state.get("urzadzenia"))
        with mock.patch("time.time", lambda: REAL_TIME() + 100):
            c, again = self.post("/api/nav/jazda/trasa", body)   # exact replay of seq 1 (clock moved: dev_seen would show)
        self.assertEqual((c, again), (200, first))
        self.assertEqual(self.snapshot(), snap)                   # no dev_seen, no jazda_set, no current change
        self.assertEqual(self.nv.state.get("urzadzenia"), devs_before)
        self.assertIsNone(navapi.jazda(DEV))
        self.boot()
        c, again = self.post("/api/nav/jazda/trasa", body)       # and after restart
        self.assertEqual((c, again), (200, first))
        self.assertEqual(self.snapshot()[1:], snap[1:])

    def test_end_replay_idempotent_after_restart(self):
        sid = str(uuid.uuid4())
        self.line(sid, 1, LA)
        (c, e1), body = self.end(sid, 2)
        self.assertEqual((c, e1["ok"]), (200, True))
        self.boot()
        snap = self.snapshot()
        c, e2 = self.post("/api/nav/jazda", body)
        self.assertEqual((c, e2), (200, e1))
        self.assertEqual(self.snapshot(), snap)

    def test_L03_crash_at_every_stage_gives_single_commit_and_unused_id(self):
        for stage in ("journaled", "next_id", "stored", "verified", "effects", "committed"):
            with self.subTest(stage=stage):
                self.setUp()
                sid = str(uuid.uuid4())
                (c, prior), _ = self.line(sid, 1, LC)             # something committed earlier in the session
                self.crash_at(stage)
                rq = str(uuid.uuid4())
                with self.assertRaises(Exception):
                    self.line(sid, 2, LA, rq=rq)
                reserved = self.sess.sessions[(DEV, sid)]["pending"]
                self.boot()                                       # recovery BEFORE any new store
                rec = self.sess.sessions[(DEV, sid)]
                idx = self.nv.index()
                self.assertIsNone(rec["pending"], stage)
                self.assertEqual(rec["next_seq"], 3)
                self.assertEqual(len(idx["routes"]), 2)
                rid = rec["lines"][lrs.line_fingerprint([tuple(x) for x in LA])]["rid"]
                self.assertEqual(rid, max(r["id"] for r in idx["routes"]))
                if reserved:
                    self.assertEqual(rid, reserved["rid"])
                self.assertGreater(idx["next_id"], rid)
                # an unrelated store never reuses the reserved id
                other = self.nv.store_route(self.nv.build_route([(1.0, 1.0), (1.01, 1.01)], "x", "gpx", with_weather=False),
                                            make_current=False, zapisana=False)
                self.assertGreater(other, rid)
                # the client's retry of the same frozen request answers from the receipt: same rid, no extra file
                n_files = len(self.files())
                (c, r), _ = self.line(sid, 2, LA, rq=rq)
                self.assertEqual((c, r["id"]), (200, rid))
                self.assertEqual(len(self.files()), n_files)
                self.assertEqual(navapi.jazda(DEV)["rid"], rid)
                self.assertIsNotNone(self.nv.route(rid))
                self.assertEqual(self.sess._verify(rid), r["version"])

    def test_L03_crash_inside_store_route_json_without_ntr_or_without_index(self):
        for variant in ("ntr_missing", "index_missing", "ntr_torn"):
            with self.subTest(variant=variant):
                self.setUp()
                sid = str(uuid.uuid4())
                rq = str(uuid.uuid4())
                if variant == "ntr_missing":
                    patcher = mock.patch.object(nav, "pack_ntr", side_effect=Crash("ntr"))
                elif variant == "index_missing":
                    real = self.nv.save_index
                    calls = {"n": 0}

                    def boom(idx):
                        calls["n"] += 1
                        if calls["n"] == 2:                       # 1 = next_id bump, 2 = store_route's index write
                            raise Crash("index")
                        return real(idx)
                    patcher = mock.patch.object(self.nv, "save_index", boom)
                else:
                    real_pack = nav.pack_ntr

                    def torn(route):
                        raise Crash("torn")
                    patcher = mock.patch.object(nav, "pack_ntr", torn)
                with patcher, self.assertRaises(Exception):
                    self.line(sid, 1, LA, rq=rq)
                if variant == "ntr_torn":                          # leave a half-written NTR behind
                    rid = self.sess.sessions[(DEV, sid)]["pending"]["rid"]
                    Path(self.nv.route_path(rid, "ntr")).write_bytes(b"NTR1\x01")
                self.boot()
                rec = self.sess.sessions[(DEV, sid)]
                self.assertIsNone(rec["pending"])
                self.assertEqual(len(self.nv.index()["routes"]), 1)
                rid = next(iter(rec["lines"].values()))["rid"]
                self.assertEqual(self.sess._verify(rid), self.nv.index()["routes"][0]["version"])
                (c, r), _ = self.line(sid, 1, LA, rq=rq)
                self.assertEqual((c, r["id"]), (200, rid))
                self.assertEqual(len(list(Path(self.nv.routes_dir).glob("*"))), 2)

    def test_L03_unrecoverable_pending_fails_closed_without_duplicate(self):
        sid, rq = str(uuid.uuid4()), str(uuid.uuid4())
        self.crash_at("journaled")
        with self.assertRaises(Exception):
            self.line(sid, 1, LA, rq=rq)
        reserved = self.sess.sessions[(DEV, sid)]["pending"]["rid"]
        with mock.patch.object(nav.Nav, "build_route", side_effect=RuntimeError("engine")):
            self.boot()                                            # recovery cannot rebuild
        self.assertEqual(self.sess.fault, "recovery_failed")
        (c, r), _ = self.line(sid, 1, LA, rq=rq)
        self.assertEqual((c, r["code"]), (503, "legacy_ledger_unavailable"))
        self.assertEqual(len(self.nv.index()["routes"]), 0)
        self.assertGreater(self.nv.index()["next_id"], reserved)   # id still burned, never handed out again
        # old contract keeps working while the new one is closed
        c, old = self.post("/api/nav/jazda/trasa", {"dev": "tablet-old-0001", "pts": LB})
        self.assertEqual(c, 200)
        self.assertGreater(old["id"], reserved)
        # operator fixes the cause, restart rolls the journal forward with the SAME rid
        self.boot()
        self.assertIsNone(self.sess.fault)
        (c, r), _ = self.line(sid, 1, LA, rq=rq)
        self.assertEqual((c, r["id"]), (200, reserved))

    def test_L03_parallel_uploads_distinct_ids_one_commit_each(self):
        import threading
        results, sids = [], [str(uuid.uuid4()) for _ in range(6)]

        def work(i):
            (c, r), _ = self.line(sids[i], 1, [[50.0 + i * 0.01, 19.0], [50.001 + i * 0.01, 19.001]], dev="tablet-par-%02d" % i)
            results.append((c, r["id"]))
        ts = [threading.Thread(target=work, args=(i,)) for i in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertTrue(all(c == 200 for c, _ in results))
        ids = [i for _, i in results]
        self.assertEqual(len(set(ids)), 6)
        idx = self.nv.index()
        self.assertEqual(sorted(r["id"] for r in idx["routes"]), sorted(ids))
        self.assertGreater(idx["next_id"], max(ids))

    def test_corrupt_session_file_fails_closed_and_is_quarantined(self):
        sid = str(uuid.uuid4())
        self.line(sid, 1, LA)
        f = next(Path(self.data, "legacy_ride_sessions").glob("*.json"))
        f.write_text("{not json")
        self.boot()
        self.assertEqual(self.sess.fault, "ledger_corrupt")
        self.assertTrue(any(p.name.endswith(".corrupt") for p in Path(self.data, "legacy_ride_sessions").iterdir()))
        (c, r), _ = self.line(str(uuid.uuid4()), 1, LB)
        self.assertEqual((c, r["code"]), (503, "legacy_ledger_unavailable"))
        self.boot()                                                # still closed after another restart (evidence kept)
        self.assertEqual(self.sess.fault, "ledger_corrupt")


class LegacyOrdering(Base):
    def test_L04_late_a_after_b_and_old_end_have_no_effect(self):
        sa, sb = str(uuid.uuid4()), str(uuid.uuid4())
        (c, a), _ = self.line(sa, 1, LA)
        (c, b), _ = self.line(sb, 1, LB)                           # new ride B; A is NOT closed by the server
        self.assertEqual(self.sess.sessions[(DEV, sa)]["state"], "superseded")
        self.assertIsNone(self.sess.sessions[(DEV, sa)]["end"])
        snap = self.snapshot()
        for call in (lambda: self.line(sa, 2, LC), lambda: self.end(sa, 2), lambda: self.ride(sa, 2, a["id"])):
            (c, r), _ = call()
            self.assertEqual((c, r["code"]), (409, "stale_session"))
        self.assertEqual(self.snapshot(), snap)
        self.assertEqual(navapi.jazda(DEV)["rid"], b["id"])
        self.assertEqual(len(self.sess.history()), 2)

    def test_L04_seq_gap_stale_seq_and_changed_payload(self):
        sid = str(uuid.uuid4())
        rq1 = str(uuid.uuid4())
        (c, first), body = self.line(sid, 1, LA, rq=rq1)
        snap = self.snapshot()
        (c, r), _ = self.line(sid, 3, LB)
        self.assertEqual((c, r["code"], r["expected_seq"]), (409, "sequence_gap", 2))
        (c, r), _ = self.line(sid, 1, LB)                           # consumed seq, new request id, other content
        self.assertEqual((c, r["code"]), (409, "stale_seq"))
        changed = dict(body, pts=LB)                                # same request id, different content
        c, r = self.post("/api/nav/jazda/trasa", changed)
        self.assertEqual((c, r["code"]), (409, "idempotency_conflict"))
        c, r = self.post("/api/nav/jazda/trasa", dict(body, request_id=rq1, name="zmieniona nazwa"))
        self.assertEqual((c, r["code"]), (409, "idempotency_conflict"))
        # request id used in another session of the same device
        (c, r), _ = self.line(str(uuid.uuid4()), 1, LB, rq=rq1)
        self.assertEqual((c, r["code"]), (409, "idempotency_conflict"))
        # unknown session cannot start above seq 1
        (c, r), _ = self.line(str(uuid.uuid4()), 2, LB)
        self.assertEqual((c, r["code"]), (409, "sequence_gap"))
        self.assertEqual(self.snapshot(), snap)

    def test_closed_session_refuses_everything_new(self):
        sid = str(uuid.uuid4())
        self.line(sid, 1, LA)
        self.end(sid, 2)
        snap = self.snapshot()
        (c, r), _ = self.line(sid, 3, LB)
        self.assertEqual((c, r["code"]), (409, "stale_session"))
        self.assertEqual(self.snapshot(), snap)

    def test_bad_fields_are_400_and_partial_trio_is_refused(self):
        sid = str(uuid.uuid4())
        for bad in ({"ride_seq": 0}, {"ride_seq": True}, {"ride_seq": "1"}, {"ride_session_id": "x"},
                    {"request_id": sid.upper()}):
            (c, r), _ = self.line(sid, 1, LA, **bad)
            self.assertEqual((c, r["code"]), (400, "bad_session_fields"), bad)
        body = {"dev": DEV, "pts": LA, "ride_session_id": sid, "ride_seq": 1}      # request_id missing
        c, r = self.post("/api/nav/jazda/trasa", body)
        self.assertEqual((c, r["code"]), (400, "bad_session_fields"))
        self.assertEqual(self.nv.index()["routes"], [])


class LegacyKnownIds(Base):
    def test_L05_unknown_other_session_and_saved_ids(self):
        sa, sb = str(uuid.uuid4()), str(uuid.uuid4())
        (c, a), _ = self.line(sa, 1, LA)
        saved = self.nv.store_route(self.nv.build_route([(50.5, 19.5), (50.51, 19.51)], "Zapisana", "planner", with_weather=False),
                                    make_current=False, zapisana=True)
        (c, b), _ = self.line(sb, 1, LB)
        self.assertEqual(navapi.jazda(DEV)["rid"], b["id"])
        # unknown id: znana false, current untouched, seq advances
        (c, r), _ = self.ride(sb, 2, 999999)
        self.assertEqual((c, r["ok"], r["znana"]), (200, True, False))
        self.assertEqual(navapi.jazda(DEV)["rid"], b["id"])
        # the other session's technical id is not known to this session
        (c, r), _ = self.ride(sb, 3, a["id"])
        self.assertFalse(r["znana"])
        self.assertEqual(navapi.jazda(DEV)["rid"], b["id"])
        # explicitly saved legacy route: known (exact version only)
        saved_version = next(r for r in self.nv.index()["routes"] if r["id"] == saved)["version"]
        (c, r), _ = self.ride(sb, 4, saved, version=saved_version + 1)
        self.assertFalse(r["znana"])
        (c, r), _ = self.ride(sb, 5, saved)
        self.assertTrue(r["znana"])
        self.assertEqual(navapi.jazda(DEV)["rid"], saved)
        # own earlier revision is known again; no new file
        n = len(self.files())
        (c, r), _ = self.ride(sb, 6, b["id"])
        self.assertTrue(r["znana"])
        self.assertEqual(len(self.files()), n)
        (c, r), _ = self.line(sb, 7, LA)                          # next operation continues the SAME session
        self.assertEqual(self.sess.sessions[(DEV, sb)]["next_seq"], 8)
        self.assertEqual(len(self.sess.history()), 2)

    def test_znana_false_then_exact_line_as_new_operation_with_next_seq(self):
        sid = str(uuid.uuid4())
        (c, r), _ = self.ride(sid, 1, 4242)                       # session may start with an id the server doesn't know
        self.assertFalse(r["znana"])
        self.assertEqual(self.sess.sessions[(DEV, sid)]["next_seq"], 2)
        (c, r), _ = self.line(sid, 2, LA)
        self.assertEqual(r["ok"], True)
        self.assertEqual(navapi.jazda(DEV)["rid"], r["id"])


class LegacyOwnership(Base):
    def setUp(self):
        super().setUp()
        self.saved_flag = navapi.legacy_session_enabled

    def tearDown(self):
        navapi.legacy_session_enabled = self.saved_flag
        if navapi.P1 is not None:
            navapi.P1.close()
            navapi.P1 = None

    def v2(self):
        cfg = Path(self.data) / "apex-route-v2.json"
        cfg.write_bytes(canonical({"enabled": True, "owner_secret_sha256": sha(b"x" * 43)}))
        cfg.chmod(0o600)
        navapi.P1 = Integration(self.nv, self.data, nav.pack_ntr, srv.log)
        navapi.legacy_session_enabled = lambda: True
        self.assertTrue(navapi.P1.enabled)

    def test_L06_old_client_without_trio_is_r81_even_with_flag_on(self):
        c, a = self.post("/api/nav/jazda/trasa", {"dev": "tablet-old-0001", "pts": LA})
        c, b = self.post("/api/nav/jazda/trasa", {"dev": "tablet-old-0001", "pts": LA})
        self.assertEqual((a["id"], a["version"]), (b["id"], b["version"]))      # R8.1 exact-retransmit dedup
        self.assertEqual(set(a), {"ok", "id", "version"})
        c, z = self.post("/api/nav/jazda", {"dev": "tablet-old-0001", "id": 99999})
        self.assertEqual(z, {"ok": True, "znana": False})
        self.assertFalse(Path(self.data, "legacy_ride_sessions").exists() and
                         list(Path(self.data, "legacy_ride_sessions").glob("*.json")))

    def test_L06_v2_active_bound_device_gets_zero_legacy_mutation_old_and_new_contract(self):
        self.nv.save_state(urzadzenia={DEV: {"t": int(time.time()), "name": "Apex"}})
        self.v2()
        issued = navapi.P1.issue(DEV)
        self.assertTrue(issued["token"])
        snap = (copy.deepcopy(self.nv.state), self.nv.index(), self.files())
        sid = str(uuid.uuid4())
        for call in (lambda: self.line(sid, 1, LA)[0], lambda: self.end(sid, 1)[0], lambda: self.ride(sid, 1, 1)[0],
                     lambda: self.post("/api/nav/jazda/trasa", {"dev": DEV, "pts": LA}),
                     lambda: self.post("/api/nav/jazda", {"dev": DEV, "stan": "koniec"})):
            c, r = call()
            self.assertEqual((c, r["code"]), (409, "v2_session_required"))
        self.assertEqual((self.nv.state, self.nv.index(), self.files()), snap)
        self.assertFalse(list(Path(self.data, "legacy_ride_sessions").glob("*.json")))
        c, ping = self.get("/api/nav/ping?k=ekran5&dev=" + DEV)
        self.assertNotIn("capabilities", ping)                       # no legacy capability for a v2-owned device

    def test_L06_v2_device_id_as_dev_is_not_registered_nor_mutating(self):
        self.nv.save_state(urzadzenia={"tablet-old-0001": {"t": 1, "name": "Apex"}})
        self.v2()
        v2dev = str(uuid.uuid4())
        with navapi.P1.service.ledger.lock:
            s = navapi.P1.service._load()
            s["wire_devices"][v2dev] = {"enabled": True, "token_sha256": "0" * 64}
            navapi.P1.service._save(s)
        before = copy.deepcopy(self.nv.state.get("urzadzenia"))
        for call in (lambda: self.line(str(uuid.uuid4()), 1, LA, dev=v2dev)[0],
                     lambda: self.post("/api/nav/jazda/trasa", {"dev": v2dev, "pts": LA}),
                     lambda: self.post("/api/nav/jazda", {"dev": v2dev, "id": 1})):
            c, r = call()
            self.assertEqual((c, r["code"]), (409, "v2_session_required"))
        c, ping = self.get("/api/nav/ping?k=ekran5&dev=" + v2dev)      # a legacy ping does not register it either
        self.assertEqual(self.nv.state.get("urzadzenia"), before)
        self.assertNotIn("capabilities", ping)
        self.assertEqual(self.nv.index()["routes"], [])


class LegacyOrphanAndScope(Base):
    def test_L07_twelve_hours_never_delete_pending_end_nor_resurrect_geometry(self):
        sid = str(uuid.uuid4())
        (c, a), _ = self.line(sid, 1, LA)
        later = time.time() + 13 * 3600
        with mock.patch("time.time", lambda: later):
            self.assertEqual(self.sess.history()[0]["status"], "orphan")
            self.assertEqual(navapi.jazda(DEV), None)                  # legacy 10 min silence: monitoring stopped
            snap = self.snapshot()
            (c, r), _ = self.line(sid, 2, LB)                          # cannot be revived by an ordinary operation
            self.assertEqual((c, r["code"]), (409, "session_orphaned"))
            (c, r), _ = self.ride(sid, 2, a["id"])
            self.assertEqual((c, r["code"]), (409, "session_orphaned"))
            self.assertEqual(self.snapshot(), snap)
            self.assertIsNone(navapi.jazda(DEV))                       # old geometry was not made current again
            (c, e), body = self.end(sid, 2)                            # the undelivered END is still accepted
            self.assertEqual((c, e["ok"]), (200, True))
            self.assertEqual(self.sess.history()[0]["status"], "closed")
        self.assertEqual(len(self.files()), 2)                         # route files kept
        self.boot()
        c, e2 = self.post("/api/nav/jazda", body)
        self.assertEqual((c, e2), (200, e))

    def test_L07_long_ride_with_heartbeats_stays_active_past_12h(self):
        sid = str(uuid.uuid4())
        t0 = time.time()
        (c, a), _ = self.line(sid, 1, LA)
        seq = 2
        for h in range(1, 14):
            with mock.patch("time.time", lambda h=h: t0 + h * 3600):
                (c, r), _ = self.ride(sid, seq, a["id"])
                self.assertEqual((c, r["znana"]), (200, True))
                seq += 1
        with mock.patch("time.time", lambda: t0 + 13 * 3600 + 5):
            self.assertEqual(self.sess.history()[0]["status"], "active")
            self.assertEqual(navapi.jazda(DEV)["rid"], a["id"])
        with mock.patch.object(lrs, "RECEIPT_WINDOW", 5):
            (c, r), _ = self.ride(sid, seq, a["id"])
        self.assertEqual(len(self.sess.sessions[(DEV, sid)]["requests"]), 5)               # bounded receipts

    def test_L07_scope_change_new_session_leaves_old_row_explicit_and_unclosed(self):
        old, new = str(uuid.uuid4()), str(uuid.uuid4())
        (c, a), _ = self.line(old, 1, LA)
        (c, b), _ = self.line(new, 1, LB)                              # client scope changed: stable id of the new scope
        rows = {r["session_id"]: r for r in self.sess.history()}
        self.assertEqual(rows[old]["status"], "superseded")
        self.assertIsNone(rows[old]["ended"])
        self.assertEqual(rows[new]["status"], "active")
        self.assertEqual(navapi.jazda(DEV)["rid"], b["id"])
        self.assertIn(a["id"], rows[old]["rids"])                      # old line remains a durable reference
        refs = self.nv.references()
        self.assertIn("legacy_ride_session", refs["durable"][a["id"]])

    def test_capacity_refuses_instead_of_pruning(self):
        with mock.patch.object(lrs, "MAX_SESSIONS", 2):
            s = [str(uuid.uuid4()) for _ in range(3)]
            self.assertEqual(self.line(s[0], 1, LA)[0][0], 200)
            self.assertEqual(self.line(s[1], 1, LB, dev="tablet-r82-0002")[0][0], 200)
            (c, r), _ = self.line(s[2], 1, LC, dev="tablet-r82-0003")
            self.assertEqual((c, r["code"]), (503, "capacity_exhausted"))
        self.assertEqual(len(self.sess.sessions), 2)
        with mock.patch.object(lrs, "MAX_LINES", 1):
            (c, r), _ = self.line(s[0], 2, LB)
            self.assertEqual((c, r["code"]), (503, "capacity_exhausted"))
            self.assertEqual(self.sess.sessions[(DEV, s[0])]["next_seq"], 2)


class FlagReader(unittest.TestCase):
    def test_only_literal_true_in_safe_file_counts(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "apex-route-v2.json"
            self.assertFalse(lrs.flag_enabled(d))
            tick = [10**18]
            for content, mode, expected in (('{"legacy_ride_session_enabled":true}', 0o600, True),
                                            ('{"legacy_ride_session_enabled":"true"}', 0o600, False),
                                            ('{"legacy_ride_session_enabled":1}', 0o600, False),
                                            ('{"enabled":true}', 0o600, False),
                                            ('{"legacy_ride_session_enabled":true}', 0o644, False),
                                            ('not json', 0o600, False)):
                p.write_text(content)
                p.chmod(mode)
                tick[0] += 10**9
                os.utime(p, ns=(tick[0], tick[0]))
                self.assertEqual(lrs.flag_enabled(d), expected, content)


if __name__ == "__main__":
    unittest.main()
