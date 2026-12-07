"""R8.2 legacy ride session ledger (capability legacy_ride_session_v1) and the shared reference model.

Scope and rules
- One logical row per (dev, ride_session_id). Different lines of ONE ride are historical technical
  revisions (numeric legacy rid + version) referenced from that row; they are never user saved.
- Every operation carries ride_session_id + ride_seq + request_id. The result is persisted per
  session, so a replay returns the earlier answer WITHOUT touching dev_seen/jazda_set/current.
- A new line is stored with a crash-safe pending journal: the journal (with the reserved rid and
  everything needed to rebuild the files) is durable BEFORE any file or index write; recovery runs
  before the listener starts, reuses the same rid and never hands it to another store_route.
- No deletion of anything. Closed/superseded/orphan sessions keep their line references (durable).
- Lock order: Nav.lock -> (v2) ledger.lock. All state changes happen under Nav.lock; nothing here
  calls back into the v2 ledger except through `ops.blocked`, which is called under Nav.lock.
- The file `<DATA>/legacy_ride_sessions/<dev>__<session>.json` is rewritten atomically (stage, fsync,
  replace, fsync parent). A corrupt file is quarantined (`.corrupt`) and the new contract fails
  closed (503) until the operator removes it; the old contract is unaffected.
"""
from __future__ import annotations
import copy
import hashlib
import json
import os
import re
import stat
import time
from pathlib import Path

from route_integrity import atomic_bytes

SCHEMA = 1
FLAG = 'legacy_ride_session_enabled'
CAPABILITY = 'legacy_ride_session_v1'
UUID_RE = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z')
DEV_RE = re.compile(r'[A-Za-z0-9_-]{4,40}\Z')
MAX_SESSIONS = 5000
MAX_LINES = 256
MAX_EVENTS = 2000
RECEIPT_WINDOW = 32
ORPHAN_S = 12 * 3600            # silence after which an ACTIVE session is reported as orphan (never deleted)
RIDE_SILENCE_S = 600            # same value as navapi.JAZDA_CISZA_S (legacy "stale ride")
STATES = ('active', 'closed', 'superseded')


class Reject(Exception):
    """Controlled refusal: nothing was changed (or only a fail-closed journal remains)."""
    def __init__(self, status, code, **extra):
        super().__init__(code)
        self.status, self.code, self.extra = status, code, extra

    def body(self):
        return dict({'ok': False, 'code': self.code}, **self.extra)


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')


def sha(b):
    return hashlib.sha256(b).hexdigest()


_FLAG_CACHE = {}


def flag_enabled(data_dir):
    """legacy_ride_session_enabled from the controlled add-on config. Independent from v2 'enabled'.
    Only a literal JSON true counts; an unsafe/unreadable/invalid file means off."""
    p = Path(data_dir) / 'apex-route-v2.json'
    try:
        st = p.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_mode & 0o077 or st.st_size > 8192:
            return False
        key = (str(p), st.st_mtime_ns, st.st_size)
        if _FLAG_CACHE.get('key') == key:
            return _FLAG_CACHE['value']
        j = json.loads(p.read_bytes())
        value = isinstance(j, dict) and j.get(FLAG) is True
        _FLAG_CACHE.update(key=key, value=value)
        return value
    except (OSError, ValueError):
        return False


def session_fields(j):
    """None when the whole trio is absent (old contract). Otherwise (sid, seq, request_id) or Reject 400."""
    keys = ('ride_session_id', 'ride_seq', 'request_id')
    present = [k in j for k in keys]
    if not any(present):
        return None
    sid, seq, rq = j.get('ride_session_id'), j.get('ride_seq'), j.get('request_id')
    if not all(present) or not (isinstance(sid, str) and UUID_RE.fullmatch(sid)
                                and isinstance(rq, str) and UUID_RE.fullmatch(rq)
                                and type(seq) is int and 1 <= seq <= 2**31 - 1):
        raise Reject(400, 'bad_session_fields')
    return sid, seq, rq


def _nav():
    import nav as module          # lazy: nav imports this module for the shared reference model
    return module


def line_fingerprint(line):
    """Exact normalized sent points only (no name/source/km, no approximate matching)."""
    return sha(json.dumps([[float(a), float(b)] for a, b in line], separators=(',', ':')).encode('ascii'))


# ------------------------------------------------------------------ shared reference model
def _int(x):
    return type(x) is int and x > 0


def build_references(idx, state, now, *, sessions=(), v2_links=(), silence_s=RIDE_SILENCE_S, history_cap=200):
    """One model for panel, archive, screen projection, delete guard and the retention dry-run.

    active_refs  = reasons that make a route 'in use' now: current, a ride with a recent heartbeat,
                   a pending (czeka) delivery, a running car drive.
    durable_refs = evidence that must never be deleted: current_history, stale/ended rides, delivered
                   deliveries, legacy ride-session lines, v2 links/rides/saved aliases (supplied by caller).
    A durable reference does NOT block reversible archive; an active one does.
    unknown      = reasons why the picture is incomplete/ambiguous. While non-empty every rid is protected.
    """
    active, durable, stale, unknown = {}, {}, set(), []

    def add(target, rid, why):
        if _int(rid):
            target.setdefault(rid, set()).add(why)

    idx = idx if isinstance(idx, dict) else {}
    state = state if isinstance(state, dict) else {}
    cur = idx.get('current')
    if cur is not None:
        if _int(cur):
            add(active, cur, 'current')
        else:
            unknown.append('current_malformed')
    rides = state.get('jazdy')
    if rides is not None and not isinstance(rides, dict):
        unknown.append('rides_malformed')
        rides = {}
    for dev, x in (rides or {}).items():
        if not isinstance(x, dict) or not _int(x.get('rid')) or not isinstance(x.get('t'), (int, float)):
            unknown.append('ride_entry_malformed')
            if isinstance(x, dict):
                add(active, x.get('rid'), 'ride_entry_malformed')
            continue
        if now - x['t'] <= silence_s:
            add(active, x['rid'], 'active_ride')
        else:
            add(durable, x['rid'], 'stale_ride')
            stale.add(x['rid'])
    boxes = state.get('przesylki')
    if boxes is not None and not isinstance(boxes, dict):
        unknown.append('deliveries_malformed')
        boxes = {}
    for x in (boxes or {}).values():
        if not isinstance(x, dict) or not _int(x.get('rid')):
            unknown.append('delivery_entry_malformed')
        elif x.get('stan') == 'czeka':
            add(active, x['rid'], 'pending_delivery')
        else:
            add(durable, x['rid'], 'delivery_history')
    drive = state.get('drive')
    if drive is not None and not isinstance(drive, dict):
        unknown.append('drive_malformed')
    else:
        for rid in (drive or {}).get('rids') or []:
            if _int(rid):
                add(active, rid, 'drive')
            else:
                unknown.append('drive_entry_malformed')
    hist = state.get('current_history')
    if hist is not None and not isinstance(hist, list):
        unknown.append('history_malformed')
        hist = []
    for x in hist or []:
        if isinstance(x, dict) and _int(x.get('rid')):
            add(durable, x['rid'], 'current_history')
        else:
            unknown.append('history_entry_malformed')
    for s in sessions:
        for rid in s.get('rids', ()):
            add(durable, rid, 'legacy_ride_session')
    for rid, why in v2_links:
        add(durable, rid, why)
    # an active ride/pending already implies durable evidence too
    for rid, why in active.items():
        durable.setdefault(rid, set()).add('active_is_durable')
    return {'active': {k: sorted(v) for k, v in active.items()},
            'durable': {k: sorted(v) for k, v in durable.items()},
            'stale': sorted(stale), 'unknown': sorted(set(unknown)),
            'history_may_be_truncated': isinstance(hist, list) and len(hist) >= history_cap}


def protected(refs, rid):
    """True unless the rid is provably free of active and durable references."""
    return bool(refs['unknown']) or rid in refs['active'] or rid in refs['durable']


def v2_legacy_refs(s):
    """Durable references from a v2 ledger STATE dict to LEGACY rids (exact legacy_links and every v2 object
    that uses a linked route: deliveries, ride events, registrations, saved aliases and their history).
    Raises ValueError/KeyError/TypeError on a malformed ledger: callers fail closed (unknown)."""
    out = []
    links = s.get('legacy_links', {})
    if not isinstance(links, dict):
        raise ValueError('legacy_links malformed')
    by_route = {}
    for rid, l in links.items():
        out.append((int(rid), 'v2_legacy_link'))
        by_route.setdefault(l['route_id'], []).append(int(rid))

    def mark(route_id, why):
        for rid in by_route.get(route_id, ()):
            out.append((rid, why))
    for d in s.get('deliveries', {}).values():
        mark(d.get('route_id'), 'v2_delivery')
    for r in s.get('rides', {}).values():
        for e in r.get('events', []):
            mark(e.get('route_id'), 'v2_ride')
    for regs in s.get('wire_registrations', {}).values():
        for r in regs.values():
            mark(r.get('route_id'), 'v2_registration')
    saved = s.get('wire_saved_routes', {})
    if not isinstance(saved, dict):
        raise ValueError('wire_saved_routes malformed')
    for r in saved.values():
        mark(r.get('route_id'), 'v2_saved_alias')
        for h in r.get('history', []) or []:
            mark(h.get('route_id') if isinstance(h, dict) else None, 'v2_saved_alias')
    return out


# ------------------------------------------------------------------ the ledger
class Sessions:
    """`ops` provides: blocked(dev)->bool (v2 owns the device; may raise), effects(dev, kind, j, rid),
    and `hook(stage)` (optional, tests only) is called between durable stages."""

    def __init__(self, nav, ops, root=None, hook=None):
        self.nav, self.ops = nav, ops
        self.lock = nav.lock
        self.dir = Path(root) if root else Path(nav.data) / 'legacy_ride_sessions'
        self.hook = hook or (lambda stage: None)
        self.sessions, self.req = {}, {}
        self.order, self.max_rid = 0, 0
        self.fault = None
        self.recovery_failed = set()
        self.last_error = None
        with self.lock:
            self._load()
            self._recover()

    # ---------------------------------------------------------- persistence
    def _path(self, dev, sid):
        return self.dir / ('%s__%s.json' % (dev, sid))

    def _write(self, rec):
        rec['updated'] = int(time.time())
        self.dir.mkdir(parents=True, exist_ok=True)       # created lazily: flag off leaves the data directory untouched
        atomic_bytes(self._path(rec['dev'], rec['sid']), canonical(rec))

    def _validate(self, rec, path):
        ok = (isinstance(rec, dict) and rec.get('schema') == SCHEMA and isinstance(rec.get('dev'), str)
              and DEV_RE.fullmatch(rec['dev']) and isinstance(rec.get('sid'), str) and UUID_RE.fullmatch(rec['sid'])
              and rec.get('state') in STATES and _int(rec.get('next_seq')) and isinstance(rec.get('lines'), dict)
              and isinstance(rec.get('events'), list) and isinstance(rec.get('requests'), dict)
              and type(rec.get('order')) is int and path.name == '%s__%s.json' % (rec['dev'], rec['sid'])
              and (rec.get('pending') is None or isinstance(rec['pending'], dict) and _int(rec['pending'].get('rid'))))
        if not ok:
            raise ValueError('invalid session record')

    def _load(self):
        self.sessions.clear()
        self.req.clear()
        for p in (sorted(self.dir.iterdir()) if self.dir.is_dir() else ()):
            if p.name.startswith('.stage-'):
                try:
                    p.unlink()
                except OSError:
                    pass
            elif p.name.endswith('.corrupt'):
                self.fault = 'ledger_corrupt'
            elif p.suffix == '.json':
                try:
                    rec = json.loads(p.read_bytes())
                    self._validate(rec, p)
                except (OSError, ValueError, TypeError, KeyError):
                    try:
                        p.rename(p.with_name(p.name + '.corrupt'))
                    except OSError:
                        pass
                    self.fault = 'ledger_corrupt'
                    continue
                self.sessions[(rec['dev'], rec['sid'])] = rec
        for key, rec in self.sessions.items():
            self.order = max(self.order, rec['order'])
            self._index(rec)
        # two ACTIVE sessions of one device can only come from a crash between "new row" and "supersede":
        # the newer one wins, the older becomes superseded (never closed, never deleted).
        by_dev = {}
        for rec in self.sessions.values():
            if rec['state'] == 'active':
                by_dev.setdefault(rec['dev'], []).append(rec)
        for dev, recs in by_dev.items():
            recs.sort(key=lambda r: r['order'])
            for old in recs[:-1]:
                old['state'], old['superseded_by'] = 'superseded', recs[-1]['sid']
                self._write(old)

    def _index(self, rec):
        for rq in rec['requests']:
            self.req[(rec['dev'], rq)] = rec['sid']
        for x in rec['lines'].values():
            self.max_rid = max(self.max_rid, x['rid'])
        if rec.get('pending'):
            self.max_rid = max(self.max_rid, rec['pending']['rid'])
            self.req[(rec['dev'], rec['pending']['request_id'])] = rec['sid']

    # ---------------------------------------------------------- recovery (before the listener)
    def _bump_next_id(self, rid):
        idx = self.nav.index()
        if idx.get('next_id', 1) <= rid:
            idx['next_id'] = rid + 1
            self.nav.save_index(idx)

    def _recover(self):
        """Roll every pending journal forward with its OWN rid. Fail closed on anything unproven."""
        idx = self.nav.index()
        if idx.get('next_id', 1) <= self.max_rid:
            idx['next_id'] = self.max_rid + 1
            self.nav.save_index(idx)
        for key, rec in sorted(self.sessions.items(), key=lambda kv: kv[1]['order']):
            p = rec.get('pending')
            if not p:
                continue
            try:
                self._finish_pending(rec, p)
            except Exception as e:                      # noqa: BLE001 - leave journal, report, stay closed
                self.recovery_failed.add(key)
                self.fault = self.fault or 'recovery_failed'
                self.last_error = type(e).__name__

    def _finish_pending(self, rec, p):
        rid, fp = p['rid'], p['fingerprint']
        if self._verify(rid) is None:
            built = self.nav.build_route([tuple(x) for x in p['line']], p['name'], 'apex', with_weather=False)
            built['id'] = rid
            built['legacy_upload_sha256'] = fp
            self.nav.store_route(built, make_current=False, zapisana=False, replace=True)
            if self._verify(rid) is None:
                raise RuntimeError('pending route not verifiable')
        j = {'dn': p.get('dn'), 'lat': p.get('lat'), 'lon': p.get('lon'), 'zrodlo': p.get('source')}
        blocked = self.ops.blocked(rec['dev'])         # v2 state unreadable raises: journal kept, fail closed
        if not blocked and rec['state'] == 'active':
            self.ops.effects(rec['dev'], 'trasa', j, rid)
        body = {'ok': True, 'id': rid, 'version': self._verify(rid), 'ride_session_id': rec['sid'],
                'ride_seq': p['seq'], 'request_id': p['request_id']}
        self._commit(rec, 'trasa', p['seq'], p['request_id'], p['digest'], body, line=(fp, rid, body['version'], p))

    def _verify(self, rid):
        """Version of rid when index row, JSON and NTR agree, else None."""
        row = next((r for r in self.nav.index()['routes'] if r['id'] == rid), None)
        route = self.nav.route(rid)
        if not row or not isinstance(route, dict) or route.get('id') != rid or route.get('version') != row.get('version'):
            return None
        try:
            with open(self.nav.route_path(rid, 'ntr'), 'rb') as f:
                if f.read() != _nav().pack_ntr(route):
                    return None
        except (OSError, ValueError, TypeError, KeyError):
            return None
        return row.get('version')

    # ---------------------------------------------------------- decision
    def _ready(self, dev):
        if self.fault:
            raise Reject(503, 'legacy_ledger_unavailable')
        if self.ops.blocked(dev):
            raise Reject(409, 'v2_session_required')

    def _decide(self, dev, sid, seq, rq, digest, kind):
        """('reply', (status, body)) for replay; ('go', rec, fresh) to process; Reject otherwise."""
        owner = self.req.get((dev, rq))
        if owner is not None:
            rec = self.sessions[(dev, owner)]
            r = rec['requests'].get(rq)
            if r is None:                                  # journaled but not committed, or other op
                p = rec.get('pending')
                if owner == sid and p and p['request_id'] == rq and p['digest'] == digest:
                    return ('go', rec, False)
                raise Reject(409, 'idempotency_conflict')
            if owner != sid or r['digest'] != digest or r['seq'] != seq:
                raise Reject(409, 'idempotency_conflict')
            return ('reply', (r['status'], r['body']))
        rec = self.sessions.get((dev, sid))
        if rec is None:
            if seq != 1:
                raise Reject(409, 'sequence_gap', ride_session_id=sid, expected_seq=1)
            if len(self.sessions) >= MAX_SESSIONS:
                raise Reject(503, 'capacity_exhausted')
            self.order += 1
            fresh = {'schema': SCHEMA, 'dev': dev, 'sid': sid, 'state': 'active', 'order': self.order,
                     'started': int(time.time()), 'last_seen': int(time.time()), 'next_seq': 1, 'current_rid': None,
                     'lines': {}, 'events': [], 'requests': {}, 'pending': None, 'end': None}
            return ('go', fresh, True)
        if (dev, sid) in self.recovery_failed:
            raise Reject(503, 'legacy_ledger_unavailable')
        if rec['state'] != 'active':
            raise Reject(409, 'stale_session', ride_session_id=sid)
        p = rec.get('pending')
        if p and p['seq'] == seq and p['request_id'] != rq:
            raise Reject(409, 'idempotency_conflict')
        if seq < rec['next_seq']:
            raise Reject(409, 'stale_seq', ride_session_id=sid, expected_seq=rec['next_seq'])
        if seq > rec['next_seq']:
            raise Reject(409, 'sequence_gap', ride_session_id=sid, expected_seq=rec['next_seq'])
        return ('go', rec, False)

    def status_of(self, rec, now=None):
        now = time.time() if now is None else now
        if rec['state'] == 'active' and now - rec.get('last_seen', 0) > ORPHAN_S:
            return 'orphan'
        return rec['state']

    # ---------------------------------------------------------- the one entry point
    def process(self, dev, kind, j, fields, *, line=None, name='', source='', build=None, now=None):
        """kind: 'trasa' | 'jazda' | 'koniec'. Returns (status, body). Raises Reject for refusals.
        `build()` constructs the route object OUTSIDE the lock; state is re-validated afterwards."""
        sid, seq, rq = fields
        digest = sha(canonical({'k': kind, 'dev': dev, 'b': j}))
        fp = line_fingerprint(line) if kind == 'trasa' else None
        built = None
        for _ in range(3):
            with self.lock:
                self._ready(dev)
                dec = self._decide(dev, sid, seq, rq, digest, kind)
                if dec[0] == 'reply':
                    return dec[1]
                rec, fresh = dec[1], dec[2]
                if self.status_of(rec, now) == 'orphan' and kind != 'koniec':
                    raise Reject(409, 'session_orphaned', ride_session_id=sid, expected_seq=rec['next_seq'])
                mapped = fp in rec['lines'] and self._row(rec['lines'][fp]['rid']) is not None
                if kind != 'trasa' or mapped or (rec.get('pending') and rec['pending']['fingerprint'] == fp) \
                        or built is not None:
                    return self._run(rec, fresh, dev, kind, j, sid, seq, rq, digest, fp, line, name, source, built)
            built = build()
        raise Reject(503, 'busy')

    def _run(self, rec, fresh, dev, kind, j, sid, seq, rq, digest, fp, line, name, source, built):
        now = int(time.time())
        if fresh:
            rec['last_seen'] = now
        rid = None
        info = None
        if kind == 'trasa':
            known = rec['lines'].get(fp)
            row = self._row(known['rid']) if known else None
            if known and row:
                rid = known['rid']
            else:
                if known:                      # mapped file vanished: store again under a NEW rid, keep the old one burned
                    rec['events'].append({'seq': seq, 'kind': 'line_remapped', 'rid': known['rid'], 't': now})
                p = rec.get('pending')
                if p and p['request_id'] == rq:
                    rid = p['rid']
                else:
                    if len(rec['lines']) >= MAX_LINES or len(rec['events']) >= MAX_EVENTS:
                        raise Reject(503, 'capacity_exhausted')
                    rid = max(self.nav.index().get('next_id', 1), self.max_rid + 1)
                    rec['pending'] = {'request_id': rq, 'seq': seq, 'digest': digest, 'rid': rid, 'fingerprint': fp,
                                      'name': name, 'source': source, 'dn': j.get('dn'), 'lat': j.get('lat'),
                                      'lon': j.get('lon'), 'line': [list(x) for x in line], 't': now}
                    self.max_rid = max(self.max_rid, rid)
                    self.req[(dev, rq)] = sid
                    self._write(rec)                    # durable journal BEFORE any file/index write
                    self.sessions[(dev, sid)] = rec
                    self.hook('journaled')
                    self._bump_next_id(rid)
                    self.hook('next_id')
                    route = built
                    route['id'] = rid
                    route['legacy_upload_sha256'] = fp
                    self.nav.store_route(route, make_current=False, zapisana=False)
                    self.hook('stored')
                if self._verify(rid) is None:
                    self.nav.store_route(self._rebuild(rec['pending']), make_current=False, zapisana=False, replace=True) \
                        if rec.get('pending') else None
                    if self._verify(rid) is None:
                        raise Reject(503, 'store_unverified')
                self.hook('verified')
            version = self._verify(rid)
            info = (fp, rid, version, {'name': name, 'source': source})
            self.ops.effects(dev, 'trasa', j, rid)
            body = {'ok': True, 'id': rid, 'version': version}
        elif kind == 'jazda':
            rid = j.get('id')
            if isinstance(rid, float) and rid == int(rid):
                rid = int(rid)
            elif isinstance(rid, str) and rid.isdigit():
                rid = int(rid)
            ok = self._known(rec, rid, j.get('version'))
            self.ops.effects(dev, 'jazda', j, rid if ok else None)
            body = {'ok': True, 'znana': ok}
            if ok:
                info = (None, rid, (self._row(rid) or {}).get('version'), None)
        else:
            self.ops.effects(dev, 'koniec', j, None)
            body = {'ok': True}
        self.hook('effects')
        body.update(ride_session_id=sid, ride_seq=seq, request_id=rq)
        self._commit(rec, kind, seq, rq, digest, body, line=info)
        return 200, body

    def _rebuild(self, p):
        route = self.nav.build_route([tuple(x) for x in p['line']], p['name'], 'apex', with_weather=False)
        route['id'] = p['rid']
        route['legacy_upload_sha256'] = p['fingerprint']
        return route

    def _row(self, rid):
        return next((r for r in self.nav.index()['routes'] if r['id'] == rid), None)

    def _known(self, rec, rid, version):
        """Unknown id => znana:false and NO current. Known = a line of THIS session, or an explicitly saved
        legacy route (exact version when the client sends one). Another session's technical id is never known."""
        if not _int(rid):
            return False
        row = self._row(rid)
        if not row:
            return False
        if version is not None and (type(version) is not int or row.get('version') != version):
            return False
        return any(x['rid'] == rid for x in rec['lines'].values()) or _nav().effective_saved(row)

    # ---------------------------------------------------------- commit
    def _commit(self, rec, kind, seq, rq, digest, body, line=None):
        now = int(time.time())
        rec['requests'][rq] = {'seq': seq, 'digest': digest, 'status': 200, 'body': body, 't': now}
        rec['next_seq'] = seq + 1
        rec['last_seen'] = now
        rec['pending'] = None
        if not rec['events'] or rec['events'][0].get('kind') != 'start':
            rec['events'].insert(0, {'seq': seq, 'kind': 'start', 't': now})
        if line is not None:
            fp, rid, version, meta = line
            if fp is not None and fp not in rec['lines']:
                rec['lines'][fp] = {'rid': rid, 'version': version, 'seq': seq}
                ev = {'seq': seq, 'kind': 'line', 'rid': rid, 't': now}
                if isinstance(meta, dict):
                    ev['name'] = str(meta.get('name') or '')[:40]
                    ev['source'] = str(meta.get('source') or '')[:16]
                rec['events'].append(ev)
            elif rec.get('current_rid') != rid:
                rec['events'].append({'seq': seq, 'kind': 'ride', 'rid': rid, 't': now})
            rec['current_rid'] = rid
        if kind == 'koniec':
            rec['state'], rec['end'] = 'closed', {'seq': seq, 't': now}
            rec['events'].append({'seq': seq, 'kind': 'end', 't': now})
            rec['current_rid'] = None
        # receipts: keep a bounded window (+ the end receipt). Older requests answer stale_seq.
        keep = sorted(rec['requests'].items(), key=lambda kv: -kv[1]['seq'])[:RECEIPT_WINDOW]
        keep_ids = {k for k, _ in keep} | ({rq} if kind == 'koniec' else set())
        for k in list(rec['requests']):
            if k not in keep_ids:
                del rec['requests'][k]
                self.req.pop((rec['dev'], k), None)
        self.req[(rec['dev'], rq)] = rec['sid']
        self.sessions[(rec['dev'], rec['sid'])] = rec
        self._write(rec)
        self.hook('committed')
        # a new/continuing session supersedes any other ACTIVE one of the device (explicit state, nothing closed)
        for other in self.sessions.values():
            if other['dev'] == rec['dev'] and other['sid'] != rec['sid'] and other['state'] == 'active' \
                    and other['order'] < rec['order']:
                other['state'], other['superseded_by'] = 'superseded', rec['sid']
                self._write(other)

    # ---------------------------------------------------------- read side (library, references, tests)
    def history(self, limit=200, now=None):
        with self.lock:
            rows = []
            for rec in sorted(self.sessions.values(), key=lambda r: -r['order'])[:limit]:
                rids = []
                for e in rec['events']:
                    if _int(e.get('rid')) and e['rid'] not in rids:
                        rids.append(e['rid'])
                for x in rec['lines'].values():
                    if x['rid'] not in rids:
                        rids.append(x['rid'])
                if rec.get('pending') and rec['pending']['rid'] not in rids:
                    rids.append(rec['pending']['rid'])
                rows.append({'key': 'legacy-session:' + rec['sid'], 'row_kind': 'legacy_session',
                             'session_id': rec['sid'], 'device': rec['dev'], 'status': self.status_of(rec, now),
                             'started': rec.get('started'), 'last_seen': rec.get('last_seen'),
                             'ended': (rec.get('end') or {}).get('t'), 'rids': rids,
                             'lines': len(rec['lines']), 'events': len(rec['events']),
                             'pending': bool(rec.get('pending'))})
            return rows

    def session_of(self, rid):
        """Newest ACTIVE session whose line (or current ride) is `rid`; None when unknown. Read-only."""
        with self.lock:
            best = None
            for rec in self.sessions.values():
                if rec['state'] != 'active':
                    continue
                if rec.get('current_rid') == rid or any(x['rid'] == rid for x in rec['lines'].values()):
                    if best is None or rec['order'] > best['order']:
                        best = rec
            return best['sid'] if best else None

    def adopt_line(self, parent_rid, rid, version):
        """A derived technical line (reroute/via) of a line of an ACTIVE session belongs to that session, so a later
        `jazda` for the new id is `znana`. Durable atomic write; refuses silently at capacity (the route stays valid)."""
        with self.lock:
            sid = self.session_of(parent_rid)
            if sid is None:
                return None
            rec = next(r for r in self.sessions.values() if r['sid'] == sid and r['state'] == 'active')
            fp = 'derived:%d' % rid
            if fp in rec['lines'] or len(rec['lines']) >= MAX_LINES or len(rec['events']) >= MAX_EVENTS:
                return None
            now = int(time.time())
            rec['lines'][fp] = {'rid': rid, 'version': version, 'seq': rec.get('next_seq', 1) - 1, 'parent': parent_rid}
            rec['events'].append({'seq': rec.get('next_seq', 1) - 1, 'kind': 'line', 'rid': rid, 't': now,
                                  'source': 'derived'})
            self.max_rid = max(self.max_rid, rid)
            self._write(rec)
            return sid

    def reference_rows(self):
        with self.lock:
            out = []
            for rec in self.sessions.values():
                rids = {x['rid'] for x in rec['lines'].values()}
                if rec.get('pending'):
                    rids.add(rec['pending']['rid'])
                out.append({'rids': sorted(rids)})
            return out
