"""R8.2 retention: rows R01-R03 of ACCEPTANCE.md + effective_saved / library_meta_version (U04 backend part).

No physical deletion exists in this release: the tests prove the references model (active vs durable), the
detach-instead-of-delete replacement of the two automatic callers, the read-only dry-run plan and a synthetic
backup/restore of legacy files + legacy session ledger + v2 ledger/blobs.  All data is synthetic.
"""
import copy
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.join(HERE, "..", "nt1100_jazdy")
TMP = tempfile.mkdtemp(prefix="nt1100-r82-ret-")
os.environ.update({
    "NT_SHARE": os.path.join(TMP, "share"), "NT_DATA": os.path.join(TMP, "data"),
    "NT_INGRESS_PEERS": "127.0.0.1", "NT_INGRESS_PORT": "0", "NT_INGEST_PORT": "0", "NT_WEATHER": "0",
    "SUPERVISOR_TOKEN": "", "NT_FIRMWARE": os.path.join(TMP, "fw"),
})
os.environ["no_proxy"] = os.environ.get("no_proxy", "") + ",127.0.0.1,localhost"
os.environ["NO_PROXY"] = os.environ["no_proxy"]
sys.path.insert(0, ADDON)
_spec = importlib.util.spec_from_file_location("server_r82_ret", os.path.join(ADDON, "server.py"))
srv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(srv)
import legacy_ride_sessions as lrs  # noqa: E402
import nav  # noqa: E402
import navapi  # noqa: E402
import route_inventory  # noqa: E402
from route_v2_integration import Integration  # noqa: E402
from route_integrity import canonical, sha  # noqa: E402

KEY = "klucz-r82-ret"
PTS = [(50.0, 19.0), (50.002, 19.002)]
SECRET_NAME = "SekretnaNazwaTrasyXYZ"


class Ops:
    """Minimal ops for tests that drive the session ledger without HTTP."""
    @staticmethod
    def blocked(dev):
        return False

    @staticmethod
    def effects(dev, kind, j, rid):
        n = navapi.NAV
        rides = dict(n.state.get("jazdy") or {})
        if kind == "koniec":
            rides.pop(dev, None)
        elif rid is not None:
            rides[dev] = {"rid": rid, "zrodlo": "apex", "t": int(time.time()), "lat": None, "lon": None, "od": int(time.time())}
        n.save_state(jazdy=rides)


def setUpModule():
    for d in (srv.RIDES, srv.INCOMING, srv.CACHE, srv.DATA):
        os.makedirs(d, exist_ok=True)
    with open(os.path.join(srv.DATA, "options.json"), "w") as f:
        json.dump({"klucz": KEY}, f)


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


def tree_hashes(*roots):
    out = {}
    for root in roots:
        root = Path(root)
        for p in sorted(root.rglob("*")):
            if p.is_file():
                out[str(p.relative_to(root.parent))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


class Base(unittest.TestCase):
    counter = 0

    @classmethod
    def setUpClass(cls):
        navapi.SRV = srv
        cls.page = srv.serve(0, srv.Page)
        cls.pu = "http://127.0.0.1:%d" % cls.page.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.page.shutdown()
        cls.page.server_close()

    def setUp(self):
        Base.counter += 1
        self.root = os.path.join(TMP, "t%d" % Base.counter)
        self.share, self.data = os.path.join(self.root, "share"), os.path.join(self.root, "data")
        os.makedirs(self.share)
        os.makedirs(self.data)
        navapi.SRV = srv
        navapi.P1 = None
        navapi.PREVIEW_IDS.clear()
        navapi.NAV = nav.Nav(self.share, self.data, lambda: {}, srv.log)
        self.nv = navapi.NAV

    def post(self, path, body):
        r = urllib.request.Request(self.pu + path, json.dumps(body).encode(), {"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(r, timeout=20) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def make(self, name="Trasa", saved=False, make_current=False, pts=PTS):
        r = self.nv.build_route(list(pts), name, "gpx", with_weather=False)
        return self.nv.store_route(r, make_current=make_current, zapisana=saved)

    def row(self, rid):
        return next(r for r in self.nv.index()["routes"] if r["id"] == rid)

    def pair(self, rid):
        return {e: Path(self.nv.route_path(rid, e)).read_bytes() for e in ("json", "ntr")}

    def sections(self):
        lib = self.nv.library_routes()
        return {k: {r["id"] for r in rows} for k, rows in lib["sections"].items()}

    def ride_entry(self, dev, rid, age=0):
        rides = dict(self.nv.state.get("jazdy") or {})
        rides[dev] = {"rid": rid, "zrodlo": "apex", "t": int(time.time()) - age, "lat": None, "lon": None, "od": 1}
        self.nv.save_state(jazdy=rides)


class ReferencesAndDelete(Base):
    def test_R01_delete_matrix_and_files_untouched(self):
        cur = self.make("cur", make_current=True)
        active = self.make("active", pts=[(51.0, 19.0), (51.002, 19.002)])
        hist = self.make("hist", pts=[(52.0, 19.0), (52.002, 19.002)])
        free = self.make("free", pts=[(53.0, 19.0), (53.002, 19.002)])
        stale = self.make("stale", pts=[(54.0, 19.0), (54.002, 19.002)])
        self.ride_entry("tablet-a-0001", active)
        self.ride_entry("tablet-b-0002", stale, age=3 * 3600)
        self.nv.note_current(hist)
        before = {r: self.pair(r) for r in (cur, active, hist, free, stale)}
        expected = {cur: "referenced", active: "referenced", hist: "referenced", stale: "referenced", free: "archive_required"}
        for rid, code in expected.items():
            c, r = self.post("/api/nav/delete", {"id": rid})
            self.assertEqual((c, r["code"]), (409, code), rid)
        self.assertEqual(self.post("/api/nav/delete", {"id": 99999})[0], 404)
        self.assertEqual({r: self.pair(r) for r in before}, before)
        self.assertEqual(len(self.nv.index()["routes"]), 5)
        # the stale ride is visible for review (not "in use"), with an explicit durable reference
        lib = self.nv.library_routes()
        stale_row = next(r for r in lib["sections"]["review"] if r["id"] == stale)
        self.assertTrue(stale_row["stale_ride"])
        self.assertIn("stale_ride", stale_row["refs"]["durable"])
        self.assertNotIn(stale, self.sections()["in_use"])
        self.assertIn(active, self.sections()["in_use"])
        with self.assertRaises(PermissionError):
            self.nv.delete_route(free)
        self.assertEqual(self.pair(free), before[free])

    def test_active_refs_block_archive_durable_refs_do_not(self):
        cur = self.make("cur", make_current=True)
        active = self.make("active", pts=[(51.0, 19.0), (51.002, 19.002)])
        hist = self.make("hist", pts=[(52.0, 19.0), (52.002, 19.002)])
        stale = self.make("stale", pts=[(54.0, 19.0), (54.002, 19.002)])
        self.ride_entry("tablet-a-0001", active)
        self.ride_entry("tablet-b-0002", stale, age=3 * 3600)
        self.nv.note_current(hist)
        for rid, expect in ((cur, 409), (active, 409), (hist, 200), (stale, 200)):
            c, r = self.post("/api/nav/library/archive", {"id": rid, "version": self.row(rid)["version"], "archived": True})
            self.assertEqual(c, expect, (rid, r))
        self.assertTrue({hist, stale} <= self.sections()["archive"])
        refs = self.nv.references()
        self.assertEqual(refs["active"][active], ["active_ride"])
        self.assertIn("current_history", refs["durable"][hist])
        self.assertNotIn(hist, refs["active"])
        # restore stays possible and keeps the durable reference
        c, r = self.post("/api/nav/library/archive", {"id": hist, "version": self.row(hist)["version"], "archived": False})
        self.assertEqual(c, 200)
        self.assertIn("current_history", self.nv.references()["durable"][hist])

    def test_pending_delivery_is_active_delivered_is_durable(self):
        a, b = self.make("a"), self.make("b", pts=[(55.0, 19.0), (55.002, 19.002)])
        self.nv.save_state(przesylki={"d1": {"rid": a, "stan": "czeka"}, "d2": {"rid": b, "stan": "odebrana"}})
        refs = self.nv.references()
        self.assertIn(a, refs["active"])
        self.assertNotIn(b, refs["active"])
        self.assertIn("delivery_history", refs["durable"][b])

    def test_ended_legacy_session_is_durable_not_in_use(self):
        sess = lrs.Sessions(self.nv, Ops)
        self.nv.legacy_sessions = sess
        sid = str(uuid.uuid4())
        line = [(50.0, 19.0), (50.5, 19.5)]
        st, body = sess.process("tablet-s-0001", "trasa", {"dn": "x"}, (sid, 1, str(uuid.uuid4())), line=line, name="n", source="apex",
                                build=lambda: self.nv.build_route(line, "n", "apex", with_weather=False))
        sess.process("tablet-s-0001", "koniec", {}, (sid, 2, str(uuid.uuid4())))
        rid = body["id"]
        refs = self.nv.references()
        self.assertNotIn(rid, refs["active"])
        self.assertIn("legacy_ride_session", refs["durable"][rid])
        self.assertEqual(self.post("/api/nav/delete", {"id": rid})[1]["code"], "referenced")
        self.assertIn(rid, self.sections()["technical"])
        self.assertEqual(self.post("/api/nav/library/archive", {"id": rid, "version": self.row(rid)["version"], "archived": True})[0], 200)

    def test_malformed_sources_are_unknown_and_protect_everything(self):
        free = self.make("free")
        self.nv.state["jazdy"] = ["not", "a", "dict"]
        refs = self.nv.references()
        self.assertEqual(refs["unknown"], ["rides_malformed"])
        self.assertTrue(lrs.protected(refs, free))
        self.assertFalse(self.nv.detach_technical(free, "preview_limit"))
        self.assertNotIn("library_inventory", self.row(free))
        self.nv.state["jazdy"] = {}
        self.nv.v2_links_fn = lambda: (_ for _ in ()).throw(ValueError("ledger unreadable"))
        self.assertIn("v2_refs_unavailable", self.nv.references()["unknown"])
        self.assertTrue(lrs.protected(self.nv.references(), free))

    def test_no_physical_delete_call_remains_outside_nav(self):
        for name in ("navapi.py", "server.py", "route_v2_integration.py"):
            src = Path(ADDON, name).read_text(encoding="utf-8")
            self.assertNotIn("delete_route(", src, name)


class PromoteAndEffectiveSaved(Base):
    def test_explicit_keep_cas_screen_projection_and_archive(self):
        old = self.make("stary")
        idx = self.nv.index()
        row = next(r for r in idx["routes"] if r["id"] == old)
        row.pop("library_technical", None)                           # old ambiguous record
        self.nv.save_index(idx)
        files = self.pair(old)
        self.assertIn(old, self.sections()["review"])
        self.assertFalse(any(r["id"] == old for r in navapi.screen_routes(self.nv.index())))
        v = self.row(old)["version"]
        self.assertEqual(self.post("/api/nav/library/promote", {"id": old, "version": v, "library_meta_version": 5})[1]["code"], "meta_conflict")
        self.assertEqual(self.post("/api/nav/library/promote", {"id": old, "version": v + 1, "library_meta_version": 0})[1]["code"], "version_conflict")
        self.assertEqual(self.post("/api/nav/library/promote", {"id": old, "version": v})[0], 400)
        self.assertEqual(self.post("/api/nav/library/promote", {"id": old, "version": v, "library_meta_version": 0})[0], 200)
        row = self.row(old)
        self.assertEqual((row["library_user_saved"], row["library_meta_version"], row["zapisana"], row["version"]), (True, 1, False, v))
        self.assertEqual(self.pair(old), files)                       # JSON/NTR not repacked
        self.assertIn(old, self.sections()["saved"])
        self.assertTrue(next(r for r in self.nv.library_routes()["sections"]["saved"] if r["id"] == old)["effective_saved"])
        picker = navapi.screen_routes(self.nv.index())
        self.assertIn(old, [r["id"] for r in picker])                 # an old Android sees it after the explicit keep
        self.assertTrue(next(r for r in picker if r["id"] == old)["zapisana"])
        self.assertEqual(self.post("/api/nav/library/promote", {"id": old, "version": v, "library_meta_version": 1})[0], 200)   # idempotent
        self.assertEqual(self.row(old)["library_meta_version"], 1)
        # CAS on archive: new UI sends both, old payload still works (R8.1)
        c, r = self.post("/api/nav/library/archive", {"id": old, "version": v, "archived": True, "library_meta_version": 0})
        self.assertEqual((c, r["code"]), (409, "meta_conflict"))
        self.assertEqual(self.post("/api/nav/library/archive", {"id": old, "version": v, "archived": True, "library_meta_version": 1})[0], 200)
        self.assertEqual(self.row(old)["library_meta_version"], 2)
        self.assertIn(old, self.sections()["archive"])
        self.assertEqual(self.post("/api/nav/library/promote", {"id": old, "version": v, "library_meta_version": 2})[1]["code"], "archived")
        self.assertEqual(self.post("/api/nav/library/archive", {"id": old, "version": v, "archived": False})[0], 200)
        self.assertEqual(self.row(old)["library_meta_version"], 3)
        self.assertEqual(self.pair(old), files)
        self.assertEqual(self.post("/api/nav/library/promote", {"id": 999, "version": 1, "library_meta_version": 0})[0], 404)

    def test_promoted_route_is_never_detached_or_dropped_from_preview_cache(self):
        rid = self.make("kept")
        self.assertTrue(self.nv.detach_technical(rid, "x") is True)    # a plain technical route would be detached ...
        rid2 = self.make("kept2", pts=[(50.5, 19.5), (50.6, 19.6)])
        idx = self.nv.index()
        row = next(r for r in idx["routes"] if r["id"] == rid2)
        row["library_user_saved"] = True
        self.nv.save_index(idx)
        self.assertFalse(self.nv.detach_technical(rid2, "x"))          # ... a kept one is not
        self.assertNotIn("library_inventory", self.row(rid2))


class DetachInsteadOfDelete(Base):
    def test_R02_preview_limit_detaches_never_deletes(self):
        saved = self.make("zapisana", saved=True)
        cur = self.make("biezaca", make_current=True, pts=[(50.7, 19.7), (50.8, 19.8)])
        base = self.nv.build_route([(50.0, 19.0), (50.001, 19.001), (50.002, 19.002)], "p", "gpx", variant="szybko", with_weather=False)
        before = {r: self.pair(r) for r in (saved, cur)}
        with mock.patch.object(self.nv, "plan", side_effect=lambda *a, **k: ([copy.deepcopy(base)], {})):
            for _ in range(55):
                navapi.goto("", variant="szybko", dest={"lat": 50.002, "lon": 19.002, "name": "Cel"},
                            start={"lat": 50.0, "lon": 19.0, "name": "Start"}, preview=True)
        rows = self.nv.index()["routes"]
        self.assertEqual(len(rows), 57)                                  # nothing removed
        self.assertTrue(all(Path(self.nv.route_path(r["id"], e)).is_file() for r in rows for e in ("json", "ntr")))
        detached = [r for r in rows if isinstance(r.get("library_inventory"), dict)]
        self.assertEqual(len(detached), 15)                               # everything beyond the 40 visible previews
        self.assertTrue(all(r["library_inventory"]["reason"] == "preview_limit" and r["library_technical"] is True for r in detached))
        self.assertEqual({r: self.pair(r) for r in before}, before)
        self.assertEqual(self.nv.index()["current"], cur)
        lib = self.nv.library_routes()
        self.assertEqual(lib["inventory"]["detached"], 15)
        self.assertEqual(lib["inventory"]["by_reason"], {"preview_limit": 15})
        flat = [r["id"] for rows_ in lib["sections"].values() for r in rows_]
        self.assertCountEqual(flat, [r["id"] for r in rows])             # every record exactly once
        self.assertIn(saved, {r["id"] for r in lib["sections"]["saved"]})

    def test_preview_that_became_referenced_is_left_alone(self):
        rid = self.make("podglad")
        self.ride_entry("tablet-a-0001", rid)
        self.assertTrue(navapi.retention_guard(rid))
        self.assertFalse(self.nv.detach_technical(rid, "preview_limit"))
        self.assertNotIn("library_inventory", self.row(rid))

    def test_rejected_detour_marks_for_inventory(self):
        alt = self.make("objazd")
        self.assertFalse(navapi.retention_guard(alt))
        self.assertTrue(self.nv.detach_technical(alt, "rejected_detour"))
        self.assertEqual(self.row(alt)["library_inventory"]["reason"], "rejected_detour")
        self.assertTrue(Path(self.nv.route_path(alt, "ntr")).is_file())
        self.nv.save_state(drive={"rids": [alt], "name": "x"})            # a running car drive protects it
        self.assertTrue(navapi.retention_guard(alt))

    def test_capacity_is_observable_and_refused_not_pruned(self):
        with mock.patch.object(nav, "DETACHED_MAX", 2):
            ids = [self.make("t%d" % i, pts=[(50.0 + i, 19.0), (50.1 + i, 19.1)]) for i in range(3)]
            self.assertTrue(self.nv.detach_technical(ids[0], "preview_limit"))
            self.assertTrue(self.nv.detach_technical(ids[1], "preview_limit"))
            with self.assertRaises(ValueError):
                self.nv.detach_technical(ids[2], "preview_limit")
        self.assertEqual(len(self.nv.index()["routes"]), 3)


class InventoryPlan(Base):
    def build(self):
        sess = lrs.Sessions(self.nv, Ops)
        self.nv.legacy_sessions = sess
        saved = self.make(SECRET_NAME, saved=True, make_current=True)
        keep = self.make("keep", pts=[(50.1, 19.0), (50.2, 19.0)])
        idx = self.nv.index()
        next(r for r in idx["routes"] if r["id"] == keep)["library_user_saved"] = True
        self.nv.save_index(idx)
        rec = self.make("pending", pts=[(50.3, 19.0), (50.4, 19.0)])
        self.nv.save_state(przesylki={"d": {"rid": rec, "stan": "czeka"}})
        detached = self.make("det", pts=[(50.5, 19.0), (50.6, 19.0)])
        self.nv.detach_technical(detached, "preview_limit")
        recent = self.make("recent", pts=[(50.7, 19.0), (50.8, 19.0)])
        old = self.make("old", pts=[(50.9, 19.0), (51.0, 19.0)])
        idx = self.nv.index()
        next(r for r in idx["routes"] if r["id"] == old)["created"] = int(time.time()) - 3 * 86400
        self.nv.save_index(idx)
        review = self.make("review", pts=[(51.1, 19.0), (51.2, 19.0)])
        arch = self.make("arch", pts=[(51.3, 19.0), (51.4, 19.0)])
        idx = self.nv.index()
        next(r for r in idx["routes"] if r["id"] == review).pop("library_technical", None)
        next(r for r in idx["routes"] if r["id"] == arch)["library_archived"] = True
        self.nv.save_index(idx)
        line = [(51.5, 19.0), (51.6, 19.0)]
        st, body = sess.process("tablet-s-0001", "trasa", {}, (str(uuid.uuid4()), 1, str(uuid.uuid4())), line=line, name="n", source="apex",
                                build=lambda: self.nv.build_route(line, "n", "apex", with_weather=False))
        sess.process("tablet-s-0001", "koniec", {}, (list(sess.sessions.values())[0]["sid"], 2, str(uuid.uuid4())))   # ended: durable only
        return dict(saved=saved, keep=keep, pending=rec, detached=detached, recent=recent, old=old, review=review, arch=arch, session=body["id"])

    def test_R02_dry_run_is_read_only_disjoint_and_never_authorises_deletion(self):
        ids = self.build()
        before = tree_hashes(self.share, self.data)
        plan = route_inventory.retention_plan(self.share, self.data)
        self.assertEqual(tree_hashes(self.share, self.data), before)       # byte-identical, nothing created
        self.assertTrue(plan["read_only"] and plan["observed_stable"])
        self.assertIs(plan["deletion_authorized"], False)
        self.assertTrue(plan["category_sum_matches_index"])
        c = {k: v["count"] for k, v in plan["categories"].items()}
        self.assertEqual(sum(c.values()), plan["index_records"], c)
        self.assertEqual((c["saved"], c["protected_active"], c["protected_durable"], c["technical_detached"], c["technical_recent"],
                          c["technical_older_candidate"], c["review_unclassified"], c["archived"], c["protected_unknown"]),
                         (2, 1, 1, 1, 1, 1, 1, 1, 0))
        self.assertEqual(plan["categories"]["technical_older_candidate"]["reasons"], {"unreferenced_technical_older_than_24h": 1})
        self.assertEqual(plan["categories"]["technical_detached"]["reasons"], {"preview_limit": 1})
        self.assertGreater(plan["categories"]["saved"]["bytes"], 0)
        self.assertEqual(plan["proposal"]["threshold_hours"], 24)
        self.assertEqual(plan["coverage"]["ride_archive_reference_coverage"], "NOT_CHECKED")
        self.assertEqual(plan["coverage"]["legacy_ride_sessions"], "checked")
        self.assertIn("absent_not_proof_of_no_references", plan["coverage"]["v2_ledger"])
        self.assertIn("R8.2_has_no_physical_deletion", plan["authorization_blockers"])
        self.assertTrue(any(b.startswith("coverage_ride_archive") for b in plan["authorization_blockers"]))
        dumped = json.dumps(plan)
        for private in (SECRET_NAME, "tablet-s-0001", "50.0", "19.0", "apex"):
            self.assertNotIn(private, dumped)
        for rid in ids.values():
            self.assertNotIn('"%d"' % rid, dumped)

    def test_unknown_or_truncated_history_is_reported_not_hidden(self):
        free = self.make("x")
        self.nv.save_state(current_history=[{"t": i, "rid": 99999} for i in range(200)])
        plan = route_inventory.retention_plan(self.share, self.data)
        self.assertEqual(plan["coverage"]["current_history"], "possibly_truncated")
        self.assertTrue(plan["history_may_be_truncated"])
        self.assertIs(plan["deletion_authorized"], False)
        self.assertIn("coverage_current_history_possibly_truncated", plan["authorization_blockers"])
        self.nv.save_state(jazdy=["bad"])
        plan = route_inventory.retention_plan(self.share, self.data)
        self.assertEqual(plan["categories"]["protected_unknown"]["count"], 1)
        self.assertEqual(plan["categories"]["technical_older_candidate"]["count"], 0)
        # a corrupt session file is surfaced
        d = Path(self.data, "legacy_ride_sessions")
        d.mkdir()
        (d / "x__y.json.corrupt").write_text("x")
        self.assertEqual(route_inventory.retention_plan(self.share, self.data)["coverage"]["legacy_ride_sessions"], "corrupt_present")

    def test_cli_plan_flag(self):
        self.build()
        out = subprocess.run([sys.executable, "-I", os.path.join(ADDON, "route_inventory.py"), "--share", self.share, "--data", self.data, "--plan"],
                             capture_output=True, text=True, timeout=60, env=dict(os.environ, PYTHONPATH=ADDON))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIs(json.loads(out.stdout)["deletion_authorized"], False)


class BackupRestore(Base):
    def test_R03_synthetic_backup_restore_ledger_blobs_legacy(self):
        cfg = Path(self.data) / "apex-route-v2.json"
        cfg.write_bytes(canonical({"enabled": True, "owner_secret_sha256": sha(b"o" * 43)}))
        cfg.chmod(0o600)
        navapi.P1 = Integration(self.nv, self.data, nav.pack_ntr, srv.log)
        self.assertTrue(navapi.P1.enabled)
        sess = lrs.Sessions(self.nv, Ops)
        self.nv.legacy_sessions = sess
        self.nv.v2_links_fn = navapi.v2_durable_links
        saved = self.make("zapisana", saved=True)
        sid = str(uuid.uuid4())
        rids = []
        for seq, pts in enumerate(([(50, 19), (50.1, 19.1)], [(50, 19), (50.2, 19.2)], [(50, 19), (50.1, 19.1)]), 1):
            st, b = sess.process("tablet-s-0001", "trasa", {}, (sid, seq, str(uuid.uuid4())), line=pts, name="n", source="apex",
                                 build=lambda pts=pts: self.nv.build_route(pts, "n", "apex", with_weather=False))
            rids.append(b["id"])
        self.assertEqual(rids[0], rids[2])
        cap_saved = navapi.P1.capture(saved)
        cap_tech = navapi.P1.capture(rids[1])
        refs_before = self.nv.references()
        now = time.time()
        plan_before = route_inventory.retention_plan(self.share, self.data, now=now)
        hist_before = sess.history()
        blob = Path(self.nv.route_path(saved, "ntr")).read_bytes()
        navapi.P1.close()
        navapi.P1 = None
        # --- backup (quiesced copy) and restore into a fresh location
        bk = Path(self.root) / "backup"
        shutil.copytree(self.share, bk / "share")
        shutil.copytree(self.data, bk / "data")
        dst = Path(self.root) / "restored"
        shutil.copytree(bk, dst)
        hashes = tree_hashes(self.share, self.data)
        restored = tree_hashes(dst / "share", dst / "data")
        strip = lambda h, root: {k.split("/", 1)[1]: v for k, v in h.items()}
        self.assertEqual(strip(hashes, None), strip(restored, None))                      # exact SHA of every file
        self.assertTrue(any(k.startswith("data/apex-route-v2/blobs/") for k in restored))
        self.assertTrue(any(k.startswith("data/legacy_ride_sessions/") for k in restored))
        # --- reopen everything from the restored copy
        navapi.NAV = nav.Nav(str(dst / "share"), str(dst / "data"), lambda: {}, srv.log)
        n2 = navapi.NAV
        navapi.P1 = Integration(n2, str(dst / "data"), nav.pack_ntr, srv.log)
        self.assertTrue(navapi.P1.enabled)
        sess2 = lrs.Sessions(n2, Ops)
        n2.legacy_sessions = sess2
        n2.v2_links_fn = navapi.v2_durable_links
        self.assertEqual(sess2.history(), hist_before)
        r_after = n2.references()
        self.assertEqual({k: v for k, v in r_after.items()}, {k: v for k, v in refs_before.items()})
        self.assertIn("v2_legacy_link", r_after["durable"][saved])
        self.assertIn("legacy_ride_session", r_after["durable"][rids[1]])
        self.assertIn("v2_legacy_link", r_after["durable"][rids[1]])
        plan_after = route_inventory.retention_plan(str(dst / "share"), str(dst / "data"), now=now)
        for k in ("categories", "coverage", "index_records", "authorization_blockers"):
            self.assertEqual(plan_after[k], plan_before[k], k)
        self.assertEqual(plan_after["coverage"]["v2_ledger"], "checked")
        self.assertIs(plan_after["deletion_authorized"], False)
        # the v2 blob is the exact legacy NTR; dedup by exact legacy_links works after restore
        w = navapi.P1.service
        self.assertEqual(w.ledger.read_blob(cap_saved["route_id"], cap_saved["revision"]), blob)
        again = navapi.P1.capture(saved)
        self.assertEqual((again["route_id"], again["revision"]), (cap_saved["route_id"], cap_saved["revision"]))
        self.assertEqual(len(list((dst / "data" / "apex-route-v2" / "blobs").rglob("*"))),
                         len(list((Path(self.data) / "apex-route-v2" / "blobs").rglob("*"))))
        # replay of a pre-backup session request is still answered from the restored ledger
        c = sess2.sessions[("tablet-s-0001", sid)]
        self.assertEqual(c["next_seq"], 4)
        navapi.P1.close()
        navapi.P1 = None


if __name__ == "__main__":
    unittest.main()
