"""R8.2.1 B / F04-F06: legacy reroute and via never overwrite their source.

Real Nav files, real add-on listener (server.Ingest / Page handlers via the screen key), real pack_ntr.
Route geometry is a deterministic synthetic fixture (Nav.plan / Nav.gh_route are replaced); nothing leaves 127.0.0.1.
These tests turn the defects reproduced by the independent probe (same id after /reroute, lost metadata, lost
promoted flag) into regressions of the NEW behaviour. Run: python3 -m unittest discover -s tests -p 'test_r821_reroute*'
"""
import copy
import hashlib
import importlib.util
import json
import os
import shutil
import struct
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.join(HERE, "..", "nt1100_jazdy")
TMP = tempfile.mkdtemp(prefix="nt1100-r821-reroute-")
os.environ.update({
    "NT_SHARE": os.path.join(TMP, "share"), "NT_DATA": os.path.join(TMP, "data"),
    "NT_INGRESS_PEERS": "127.0.0.1", "NT_INGRESS_PORT": "0", "NT_INGEST_PORT": "0", "NT_WEATHER": "0",
    "SUPERVISOR_TOKEN": "", "NT_FIRMWARE": os.path.join(TMP, "fw"),
})
os.environ["no_proxy"] = os.environ.get("no_proxy", "") + ",127.0.0.1,localhost"
os.environ["NO_PROXY"] = os.environ["no_proxy"]
sys.path.insert(0, ADDON)
_spec = importlib.util.spec_from_file_location("server_r821_reroute", os.path.join(ADDON, "server.py"))
srv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(srv)
import nav  # noqa: E402
import navapi  # noqa: E402
from route_integrity import inspect_ntr  # noqa: E402

KEY = "klucz-r821"
A = {"X-Klucz": KEY}
LINE = [(50.0, 19.0), (50.001, 19.001), (50.002, 19.002), (50.003, 19.003), (50.004, 19.004), (50.005, 19.005)]
SHIFT = [(50.003, 19.0035), (50.0045, 19.0075), (50.006, 19.009)]       # a genuinely different geometry
OTHER = [(50.1, 19.1), (50.101, 19.101), (50.102, 19.102)]


_URLOPEN = urllib.request.urlopen


def _only_local(req, *a, **k):
    from urllib.parse import urlsplit
    url = req.full_url if isinstance(req, urllib.request.Request) else str(req)
    if (urlsplit(url).hostname or "") not in ("127.0.0.1", "localhost", "::1"):
        raise urllib.error.URLError("test without internet")
    return _URLOPEN(req, *a, **k)


def setUpModule():
    urllib.request.urlopen = _only_local
    for d in (srv.RIDES, srv.INCOMING, srv.CACHE, srv.DATA):
        os.makedirs(d, exist_ok=True)
    with open(os.path.join(srv.DATA, "options.json"), "w") as f:
        json.dump({"klucz": KEY}, f)


def tearDownModule():
    urllib.request.urlopen = _URLOPEN
    shutil.rmtree(TMP, ignore_errors=True)


def old_parse_ntr(blob):
    """Independent re-implementation of what the (unchanged) screen / old Android reader checks: fixed header,
    exact total length, id and version from the header. No use of nav.py or route_integrity."""
    head = struct.Struct("<4sBBHIIIHHHHH40s")
    magic, ver, variant, nwp, rid, version, n, nt, nl, nc, nw, _res, name = head.unpack_from(blob)
    assert magic == b"NTR1" and ver == 1, "magic/version"
    assert len(blob) == head.size + n * 14 + nt * 40 + nl * 8 + nc * 8 + nw * 12 + nwp * 40, "exact length"
    return {"id": rid, "version": version, "points": n, "name": name.split(b"\0", 1)[0].decode("utf-8")}


def sha(b):
    return hashlib.sha256(b).hexdigest()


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
        navapi.NAV = self.nv = nav.Nav(self.share, self.data, lambda: {}, srv.log)
        self.shifted = None

    # ---- fixtures
    def route(self, pts=LINE, name="Zrodlo"):
        return self.nv.build_route(pts, name, "gpx", variant="szybko", with_weather=False)

    def store(self, name="Zrodlo", pts=LINE, saved=False, current=False, history=False):
        rid = self.nv.store_route(self.route(pts, name), make_current=current, zapisana=saved)
        if history:
            self.nv.note_current(rid)
        return rid

    def pair(self, rid):
        return tuple(Path(self.nv.route_path(rid, e)).read_bytes() for e in ("json", "ntr"))

    def row(self, rid):
        return copy.deepcopy(next(r for r in self.nv.index()["routes"] if r["id"] == rid))

    def hist(self):
        return [x["rid"] for x in self.nv.state.get("current_history", [])]

    def plan_shifted(self):
        """Replaces the router with a deterministic, genuinely different geometry."""
        def plan(points, variants, avoid, name="", *a, **kw):
            r = self.nv.build_route(SHIFT, name or "objazd", "silnik", variant="szybko", with_weather=False)
            return [r], {}
        return mock.patch.object(self.nv, "plan", side_effect=plan)

    def post(self, path, body, headers=A):
        r = urllib.request.Request(self.iu + path, json.dumps(body).encode(),
                                   {"Content-Type": "application/json", **headers}, method="POST")
        try:
            with urllib.request.urlopen(r, timeout=20) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def assert_original_untouched(self, rid, pair, row):
        self.assertEqual(self.pair(rid), pair)
        self.assertEqual(self.row(rid), row)

    def assert_new_line(self, new_id, parent, parent_row, resp=None):
        self.assertIsInstance(new_id, int)
        self.assertGreater(new_id, 0)
        self.assertLessEqual(new_id, 0xffffffff)
        self.assertNotEqual(new_id, parent)
        row = self.row(new_id)
        self.assertIs(row["zapisana"], False)
        self.assertIs(row.get("library_technical"), True)
        for k in ("library_user_saved", "library_archived", "library_meta_version", "library_inventory"):
            self.assertNotIn(k, row, k)                                     # nothing inherited
        self.assertFalse(nav.effective_saved(row))
        self.assertEqual((row["parent_id"], row["parent_version"]), (parent, parent_row["version"]))
        route = self.nv.route(new_id)
        self.assertEqual((route["id"], route["version"]), (new_id, row["version"]))
        self.assertEqual((route["parent_id"], route["parent_version"]), (parent, parent_row["version"]))
        self.assertIs(route["zapisana"], False)
        blob = Path(self.nv.route_path(new_id, "ntr")).read_bytes()
        self.assertEqual(blob, nav.pack_ntr(route))
        head = old_parse_ntr(blob)                                           # F06: old parser, header = response
        self.assertEqual((head["id"], head["version"]), (new_id, row["version"]))
        self.assertEqual(inspect_ntr(blob)["legacy_id"], new_id)
        if resp is not None:
            self.assertEqual((resp["id"], resp["version"]), (new_id, row["version"]))
        return row


class RerouteHttp(Base):
    def test_active_current_source(self):
        src = self.store(current=True, history=True)
        pair, row = self.pair(src), self.row(src)
        hist0 = self.hist()
        with self.plan_shifted():
            c, r = self.post("/api/nav/reroute", {"id": src, "lat": 50.002, "lon": 19.002, "heading": 0})
        self.assertEqual(c, 200, r)
        self.assertEqual(set(r), {"ok", "id", "version", "km", "min"})       # endpoint fields/types unchanged
        self.assertTrue(all(type(r[k]) is int for k in ("id", "version", "min")))
        self.assertIsInstance(r["km"], float)
        self.assert_original_untouched(src, pair, row)
        self.assert_new_line(r["id"], src, row, r)
        self.assertEqual(self.nv.index()["current"], r["id"])                # the source was current
        self.assertEqual(self.hist()[len(hist0):], [r["id"]])                # history ref exactly once
        self.assertEqual(self.hist().count(src), 1)                          # the old reference is not rewritten

    def test_saved_source_not_current_never_takes_current(self):
        other = self.store("Inna", OTHER, current=True)
        src = self.store("Moja", saved=True)
        pair, row = self.pair(src), self.row(src)
        self.assertIs(row["zapisana"], True)
        with self.plan_shifted():
            c, r = self.post("/api/nav/reroute", {"id": src, "lat": 50.002, "lon": 19.002})
        self.assertEqual(c, 200, r)
        self.assert_original_untouched(src, pair, row)
        new_row = self.assert_new_line(r["id"], src, row, r)
        self.assertEqual(self.nv.index()["current"], other)                  # not the source's line
        self.assertNotIn(r["id"], self.hist())
        self.assertNotIn(new_row["id"], {x["id"] for x in self.nv.library_routes()["sections"]["saved"]})

    def test_saved_and_current_source_keeps_original_saved(self):
        src = self.store("Moja", saved=True, current=True, history=True)
        pair, row = self.pair(src), self.row(src)
        with self.plan_shifted():
            c, r = self.post("/api/nav/reroute", {"id": src, "lat": 50.002, "lon": 19.002})
        self.assertEqual(c, 200, r)
        self.assert_original_untouched(src, pair, row)
        self.assert_new_line(r["id"], src, row, r)
        self.assertEqual(self.nv.index()["current"], r["id"])
        sections = self.nv.library_routes()["sections"]
        self.assertEqual([x["id"] for x in sections["saved"]], [src])        # My routes unchanged
        self.assertIn(r["id"], [x["id"] for x in sections["in_use"]])        # the new line is only "in use"

    def test_promoted_source_keeps_flag_and_meta_version(self):
        src = self.store("Techniczna")
        self.assertEqual(self.nv.library_promote(src, self.row(src)["version"], 0), "ok")
        pair, row = self.pair(src), self.row(src)
        self.assertEqual((row["zapisana"], row["library_user_saved"], row["library_meta_version"]), (False, True, 1))
        with self.plan_shifted():
            c, r = self.post("/api/nav/reroute", {"id": src, "lat": 50.002, "lon": 19.002})
        self.assertEqual(c, 200, r)
        self.assert_original_untouched(src, pair, row)                       # PROMOTED_FLAG/META no longer None
        self.assert_new_line(r["id"], src, row, r)
        self.assertEqual(self.row(src)["library_user_saved"], True)
        self.assertEqual(self.row(src)["library_meta_version"], 1)

    def test_historical_source_creates_technical_line_only(self):
        src = self.store("Dawna", history=True)
        cur = self.store("Teraz", OTHER, current=True)
        pair, row = self.pair(src), self.row(src)
        hist0 = self.hist()
        with self.plan_shifted():
            c, r = self.post("/api/nav/reroute", {"id": src, "lat": 50.002, "lon": 19.002})
        self.assertEqual(c, 200, r)
        self.assert_original_untouched(src, pair, row)
        self.assert_new_line(r["id"], src, row, r)
        self.assertEqual(self.nv.index()["current"], cur)
        self.assertEqual(self.hist(), hist0)
        self.assertIn(src, self.hist())                                      # historical reference intact (not rewritten)

    def test_reroute_chain_keeps_every_original(self):
        src = self.store(current=True)
        originals = {src: (self.pair(src), self.row(src))}
        cur = src
        for _ in range(3):
            with self.plan_shifted():
                c, r = self.post("/api/nav/reroute", {"id": cur, "lat": 50.0035, "lon": 19.0035})
            self.assertEqual(c, 200, r)
            self.assertNotIn(r["id"], originals)
            originals[r["id"]] = (self.pair(r["id"]), self.row(r["id"]))
            self.assertEqual(self.row(r["id"])["parent_id"], cur)
            self.assertEqual(self.nv.index()["current"], r["id"])
            cur = r["id"]
        for rid, (pair, row) in originals.items():
            if rid != cur:
                self.assert_original_untouched(rid, pair, row)
        self.assertEqual(len(self.nv.index()["routes"]), 4)
        self.assertEqual(len(set(self.hist())), len(self.hist()))            # one history ref per line

    def test_missing_source_is_refused_without_writes(self):
        with self.plan_shifted():
            c, r = self.post("/api/nav/reroute", {"id": 999, "lat": 50.0, "lon": 19.0})
        self.assertNotEqual(c, 200)
        self.assertEqual(self.nv.index()["routes"], [])


class StaleAndFailure(Base):
    """F06: late/stale reroute and a failing write never touch a foreign current or the previous blob."""

    def test_foreign_current_change_during_planning_is_409(self):
        src = self.store(current=True, history=True)
        foreign = self.store("Obca", OTHER)
        pair, row = self.pair(src), self.row(src)

        def plan(points, variants, avoid, name="", *a, **kw):
            self.nv.set_current(foreign)                                     # another process switches current mid-plan
            return [self.nv.build_route(SHIFT, name, "silnik", variant="szybko", with_weather=False)], {}
        before_hist = self.hist()
        with mock.patch.object(self.nv, "plan", side_effect=plan):
            c, r = self.post("/api/nav/reroute", {"id": src, "lat": 50.002, "lon": 19.002})
        self.assertEqual((c, r["code"]), (409, "stale_route"))
        self.assertEqual(self.nv.index()["current"], foreign)                # foreign current untouched
        self.assert_original_untouched(src, pair, row)
        self.assertEqual(len(self.nv.index()["routes"]), 2)                  # no stray line, no stray files
        self.assertEqual(sorted(os.listdir(self.nv.routes_dir)), sorted("%d.%s" % (i, e) for i in (src, foreign) for e in ("json", "ntr")))
        self.assertEqual(self.hist(), before_hist)

    def test_source_replaced_during_planning_is_409(self):
        src = self.store(current=True)
        edited = self.nv.route(src)

        def plan(points, variants, avoid, name="", *a, **kw):
            self.nv.store_route(edited, make_current=False, replace=True)     # a new version of the source appears
            return [self.nv.build_route(SHIFT, name, "silnik", variant="szybko", with_weather=False)], {}
        with mock.patch.object(self.nv, "plan", side_effect=plan):
            c, r = self.post("/api/nav/reroute", {"id": src, "lat": 50.002, "lon": 19.002})
        self.assertEqual((c, r["code"]), (409, "stale_route"))
        self.assertEqual(self.nv.index()["current"], src)
        self.assertEqual(len(self.nv.index()["routes"]), 1)

    def test_non_current_source_with_changed_current_is_technical_only(self):
        src = self.store("Zrodlo")
        a = self.store("A", OTHER, current=True)
        b = self.store("B", OTHER)
        pair, row = self.pair(src), self.row(src)

        def plan(points, variants, avoid, name="", *a_, **kw):
            self.nv.set_current(b)
            return [self.nv.build_route(SHIFT, name, "silnik", variant="szybko", with_weather=False)], {}
        with mock.patch.object(self.nv, "plan", side_effect=plan):
            c, r = self.post("/api/nav/reroute", {"id": src, "lat": 50.002, "lon": 19.002})
        self.assertEqual(c, 200, r)
        self.assertEqual(self.nv.index()["current"], b)                      # never taken by the technical line
        self.assert_original_untouched(src, pair, row)
        self.assert_new_line(r["id"], src, row, r)
        self.assertIn(a, [x["id"] for x in self.nv.index()["routes"]])

    def test_failing_write_keeps_previous_blob_and_current(self):
        src = self.store(current=True)
        pair, row = self.pair(src), self.row(src)
        idx0 = self.nv.index()
        real = self.nv.save_index

        def boom(idx):
            raise OSError("disk full")
        with self.plan_shifted(), mock.patch.object(self.nv, "save_index", side_effect=boom):
            c, r = self.post("/api/nav/reroute", {"id": src, "lat": 50.002, "lon": 19.002})
        self.assertNotEqual(c, 200)
        self.assert_original_untouched(src, pair, row)
        self.assertEqual(self.nv.index(), idx0)                              # index/current exactly as before
        self.assertEqual(self.hist().count(src), 0)
        # orphan files of the failed attempt are protected: the next line gets a DIFFERENT id and nothing is overwritten
        orphan = [int(n.split(".")[0]) for n in os.listdir(self.nv.routes_dir) if int(n.split(".")[0]) != src]
        with self.plan_shifted():
            c, r2 = self.post("/api/nav/reroute", {"id": src, "lat": 50.002, "lon": 19.002})
        self.assertEqual(c, 200, r2)
        self.assertNotIn(r2["id"], orphan)
        self.assertEqual(self.pair(src), pair)

    def test_numbering_and_capacity_are_checked_before_any_write(self):
        src = self.store(current=True)
        idx = self.nv.index()
        idx["next_id"] = 0xffffffff + 1
        idx["routes"][0]["id"] = src
        self.nv.save_index(idx)
        files = sorted(os.listdir(self.nv.routes_dir))
        # a reserved id of the session ledger is never handed out
        self.nv.legacy_sessions = mock.Mock(max_rid=0xffffffff, session_of=lambda r: None, adopt_line=lambda *a: None)
        with self.plan_shifted():
            c, r = self.post("/api/nav/reroute", {"id": src, "lat": 50.002, "lon": 19.002})
        self.assertEqual((c, r["code"]), (503, "capacity_exhausted"))
        self.assertEqual(sorted(os.listdir(self.nv.routes_dir)), files)
        self.nv.legacy_sessions = None
        idx = self.nv.index()
        idx["next_id"] = 2
        self.nv.save_index(idx)
        with mock.patch.object(nav, "ROUTES_MAX", 1), self.plan_shifted():
            c, r = self.post("/api/nav/reroute", {"id": src, "lat": 50.002, "lon": 19.002})
        self.assertEqual((c, r["code"]), (503, "capacity_exhausted"))
        self.assertEqual(sorted(os.listdir(self.nv.routes_dir)), files)
        self.assertEqual(len(self.nv.index()["routes"]), 1)                  # explicit refusal, never pruning

    def test_stale_numbering_counter_cannot_reuse_an_existing_id(self):
        a = self.store("A")
        b = self.store("B", OTHER)
        idx = self.nv.index()
        idx["next_id"] = 1                                                   # damaged counter points at existing ids
        self.nv.save_index(idx)
        pairs = {a: self.pair(a), b: self.pair(b)}
        c = self.nv.store_route(self.route(SHIFT, "Nowa"), make_current=False)
        self.assertNotIn(c, (a, b))
        self.assertEqual({k: self.pair(k) for k in (a, b)}, pairs)


class ViaPlace(Base):
    def gh(self):
        def gh_route(legs, variant, avoid, heading=None, levels=None):
            return {"pts": [tuple(p) for p in SHIFT], "instr": []}
        return mock.patch.object(self.nv, "gh_route", side_effect=gh_route)

    def test_via_on_current_route_is_a_new_line(self):
        src = self.store(current=True, history=True)
        pair, row = self.pair(src), self.row(src)
        hist0 = self.hist()
        with self.gh():
            new = self.nv.via_place(50.0025, 19.0025, {"lat": 50.0045, "lon": 19.0075, "name": "Orlen"})
        self.assertNotEqual(new["id"], src)
        self.assert_original_untouched(src, pair, row)
        self.assert_new_line(new["id"], src, row)
        self.assertEqual(self.nv.index()["current"], new["id"])
        self.assertEqual(self.hist()[len(hist0):], [new["id"]])              # exactly once, written by the helper
        self.assertIn("Orlen", [w["name"] for w in self.nv.route(new["id"])["waypoints"]])

    def test_via_http_screen_and_panel_write_history_once(self):
        src = self.store(current=True, history=True)
        pair, row = self.pair(src), self.row(src)
        hist0 = self.hist()
        with self.gh():
            c, r = self.post("/api/nav/via", {"lat": 50.0025, "lon": 19.0025, "plat": 50.0045, "plon": 19.0075, "name": "Orlen"})
        self.assertEqual(c, 200, r)
        self.assertEqual(set(r), {"ok", "id", "version", "km", "min"})
        self.assert_original_untouched(src, pair, row)
        self.assert_new_line(r["id"], src, row, r)
        self.assertEqual(self.hist()[len(hist0):], [r["id"]])
        self.assertEqual(self.nv.index()["current"], r["id"])

    def test_via_without_current_route_keeps_a_new_technical_id(self):
        other = self.store("Nie bieżąca", OTHER)
        pair, row = self.pair(other), self.row(other)
        with self.plan_shifted():
            new = self.nv.via_place(50.0, 19.0, {"lat": 50.006, "lon": 19.009, "name": "Stacja"})
        self.assertNotEqual(new["id"], other)
        self.assert_original_untouched(other, pair, row)
        row_new = self.row(new["id"])
        self.assertEqual((row_new["zapisana"], row_new.get("library_technical")), (False, True))
        self.assertNotIn("parent_id", row_new)
        self.assertEqual(self.nv.index()["current"], new["id"])              # unchanged legacy semantics
        self.assertEqual(self.hist().count(new["id"]), 1)

    def test_via_off_route_plans_from_position_and_keeps_the_source(self):
        src = self.store(current=True)
        pair, row = self.pair(src), self.row(src)
        with self.plan_shifted():
            new = self.nv.via_place(50.2, 19.2, {"lat": 50.3, "lon": 19.3, "name": "Daleko"})   # > 500 m from the route
        self.assertNotEqual(new["id"], src)
        self.assert_original_untouched(src, pair, row)
        self.assertEqual(self.nv.index()["current"], new["id"])

    def test_via_foreign_current_during_planning_is_409(self):
        src = self.store(current=True)
        foreign = self.store("Obca", OTHER)

        def gh_route(*a, **kw):
            self.nv.set_current(foreign)
            return {"pts": [tuple(p) for p in SHIFT], "instr": []}
        with mock.patch.object(self.nv, "gh_route", side_effect=gh_route):
            c, r = self.post("/api/nav/via", {"lat": 50.0025, "lon": 19.0025, "plat": 50.0045, "plon": 19.0075, "name": "Orlen"})
        self.assertEqual((c, r["code"]), (409, "stale_route"))
        self.assertEqual(self.nv.index()["current"], foreign)
        self.assertEqual(len(self.nv.index()["routes"]), 2)


class CallSites(Base):
    """Every call site: new numeric id, original untouched; one negative test for re-using an existing id."""

    def test_alternatives_and_alts_use_new_ids_and_never_take_current(self):
        src = self.store(current=True, history=True)
        pair, row = self.pair(src), self.row(src)
        with self.plan_shifted():
            a = self.nv.alternatives(src, 50.0, 19.0, None, "inaczej")
            alts = None
            try:
                alts = self.nv.alternatives_all(src, 50.0, 19.0)
            except RuntimeError:
                pass                                                         # "same road" filter may refuse; ids below still checked
        self.assertNotEqual(a["id"], src)
        self.assert_original_untouched(src, pair, row)
        self.assert_new_line(a["id"], src, row, a)
        self.assertEqual(self.nv.index()["current"], src)
        self.assertEqual(self.hist().count(a["id"]), 0)
        ids = [r["id"] for r in self.nv.index()["routes"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_car_drive_detour_uses_a_new_id(self):
        src = self.store(pts=[(50.0 + 0.01 * k, 19.0 + 0.01 * k) for k in range(40)], current=True)
        pair, row = self.pair(src), self.row(src)
        navapi.drive_start(src)
        pos = {"lat": 50.0005, "lon": 19.0005, "age_s": 1}
        inc = {"incidents": [{"idx": 10, "delay_s": 900, "km": 14.0, "len_m": 100, "closed": 0, "text": "korek"}],
               "delay_s": 900, "closed": 0, "t": 0}
        with self.plan_shifted(), mock.patch.object(navapi, "phone_position", return_value=pos), \
                mock.patch.object(self.nv, "traffic", return_value=inc), \
                mock.patch.object(srv, "send_notification", return_value=None), \
                mock.patch.object(navapi, "gpx_link", return_value="http://127.0.0.1/x"):
            out = navapi.drive_check()
        self.assertEqual(out, "objazd")
        self.assert_original_untouched(src, pair, row)
        alt_id = navapi.drive()["alert"]["alt"]
        self.assertNotEqual(alt_id, src)
        self.assertEqual(self.row(alt_id)["zapisana"], False)
        self.assertEqual(self.nv.index()["current"], src)

    def test_store_route_refuses_every_reuse_of_an_existing_id(self):
        src = self.store("Zapisana", saved=True, current=True)
        self.nv.library_promote(src, self.row(src)["version"], 0)           # no-op for saved rows: keeps meta untouched
        pair, row = self.pair(src), self.row(src)
        for make_current in (True, False):
            for zapisana in (None, True, False):
                dup = copy.deepcopy(self.nv.route(src))
                dup["name"] = "Podmieniona"
                with self.assertRaises(nav.RouteIdCollision):
                    self.nv.store_route(dup, make_current=make_current, zapisana=zapisana)
                self.assert_original_untouched(src, pair, row)
        # the same for ids that exist only as files (orphans) and for malformed ids
        orphan = copy.deepcopy(self.route())
        orphan["id"] = 777
        Path(self.nv.route_path(777, "json")).write_text("{}")
        with self.assertRaises(nav.RouteIdCollision):
            self.nv.store_route(orphan, make_current=False)
        self.assertEqual(Path(self.nv.route_path(777, "json")).read_text(), "{}")
        for bad in (-1, 2 ** 32, "7", 1.5):
            r = self.route()
            r["id"] = bad
            with self.assertRaises(ValueError):
                self.nv.store_route(r, make_current=False)

    def test_replace_keeps_library_metadata(self):
        rid = self.store("Techniczna")
        self.assertEqual(self.nv.library_promote(rid, self.row(rid)["version"], 0), "ok")
        self.assertEqual(self.nv.library_archive(rid, self.row(rid)["version"], True), "ok")
        meta = {k: v for k, v in self.row(rid).items() if k.startswith("library_")}
        r = self.nv.route(rid)
        self.nv.store_route(r, make_current=False, replace=True)
        self.assertEqual({k: v for k, v in self.row(rid).items() if k.startswith("library_")}, meta)

    def test_session_line_stays_known_after_reroute(self):
        """With the legacy ride-session ledger on, a line derived from a session line belongs to that session, so the
        screen's next `jazda` for the new id is `znana` (otherwise a reroute would silently drop the ride)."""
        Path(self.data, "apex-route-v2.json").write_text(json.dumps({"enabled": False, "legacy_ride_session_enabled": True}))
        os.chmod(Path(self.data, "apex-route-v2.json"), 0o600)
        navapi.NAV = self.nv = nav.Nav(self.share, self.data, lambda: {}, srv.log)
        sess = navapi.legacy_sessions()
        import uuid
        sid = str(uuid.uuid4())
        body = {"dev": "tablet-r821-01", "name": "Linia", "zrodlo": "apex", "pts": [list(p) for p in LINE],
                "ride_session_id": sid, "ride_seq": 1, "request_id": str(uuid.uuid4()), "lat": 50.0, "lon": 19.0}
        c, first = self.post("/api/nav/jazda/trasa", body)
        self.assertEqual(c, 200, first)
        src = first["id"]
        self.assertEqual(sess.session_of(src), sid)
        pair, row = self.pair(src), self.row(src)
        with self.plan_shifted():
            c, r = self.post("/api/nav/reroute", {"id": src, "lat": 50.002, "lon": 19.002})
        self.assertEqual(c, 200, r)
        self.assert_original_untouched(src, pair, row)
        self.assertEqual(self.row(r["id"])["parent_id"], src)
        self.assertEqual(self.nv.route(r["id"])["parent_session"], sid)
        ride = {"dev": "tablet-r821-01", "id": r["id"], "zrodlo": "apex", "lat": 50.0, "lon": 19.0,
                "ride_session_id": sid, "ride_seq": 2, "request_id": str(uuid.uuid4())}
        c, j = self.post("/api/nav/jazda", ride)
        self.assertEqual(c, 200, j)
        self.assertIs(j["znana"], True)


if __name__ == "__main__":
    unittest.main()
