"""R8.2 SavedRoute: a conscious, named pointer to one EXACT immutable RouteArtifact revision.

Not a RouteArtifact, not a RideSession. Stored in the single v2 ledger (`wire_saved_routes`) and always
mutated under `ledger.lock` through `WireService._txn`: the mutation and the idempotency receipt are one
atomic `_save`. No legacy writes, no dedup by name/km/geometry, no physical delete, no automatic GC.
Enabled only by `saved_routes_enabled` (see route_v2_integration.config) and per-device `routes:save` grant.
"""
from __future__ import annotations
import base64
import hashlib
import json
import re
import secrets
import unicodedata
import uuid
from route_integrity import canonical, sha, inspect_ntr, HEX
from route_v2 import WireError, need, digest, integer, strict_json, new_id, uid, PREFIX, MAX_JSON

SAVED = PREFIX + 'saved-route/'
LIST = PREFIX + 'saved-routes'
GRANT = 'routes:save'
MAX_SAVED = 20000          # provisional: refuse (503), never prune
MAX_HISTORY = 1000         # per saved route; refuse (503), never drop
MAX_TEST_DEVICES = 16
UUID36 = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z')
CREATE_FIELDS = ('intent_id', 'request_id', 'created_at_ms', 'name', 'blob_sha256', 'geometry_sha256',
                 'result_id', 'route_id', 'revision', 'ride_session_id')
UPDATE_FIELDS = ('request_id', 'expected_meta_version', 'name', 'route_id', 'revision', 'blob_sha256', 'geometry_sha256')
ARCHIVE_FIELDS = ('request_id', 'expected_meta_version', 'archived')


def cuid(x):
    """Canonical lowercase 36-char UUID only (new API; legacy 32-hex form is not accepted here)."""
    need(isinstance(x, str) and UUID36.fullmatch(x) is not None)
    try:
        need(str(uuid.UUID(x)) == x)
    except ValueError:
        raise WireError(400, 'bad_request') from None
    return x


def intent_request_id(intent_id):
    """Java UUID.nameUUIDFromBytes(UTF8('nt1100.save-intent.v1:' + intent_id)): MD5 raw bytes, version 3."""
    b = bytearray(hashlib.md5(('nt1100.save-intent.v1:' + intent_id).encode('utf-8')).digest())
    b[6] = (b[6] & 0x0f) | 0x30
    b[8] = (b[8] & 0x3f) | 0x80
    return str(uuid.UUID(bytes=bytes(b)))


def clean_name(x, code='bad_name', maximum=120):
    need(isinstance(x, str), code)
    n = x.strip()
    need(1 <= len(n) <= maximum, code)
    # Reject (never silently strip) control, surrogate and line/paragraph separator characters.
    need(not any(unicodedata.category(c) in ('Cc', 'Cs', 'Zl', 'Zp') for c in n), code)
    return n


def clean_label(x):
    return clean_name(x, 'bad_label', 40)


def attach(wire, enabled):
    """Wire the SavedRoutes helper onto a WireService. `enabled` mirrors saved_routes_enabled."""
    wire.saved = SavedRoutes(wire)
    wire.saved_enabled = bool(enabled)
    return wire.saved


def single_json(headers):
    need(headers.get('content-type', '').split(';')[0].strip().lower() == 'application/json', 'bad_content_type', 415)


class SavedRoutes:
    def __init__(self, wire):
        self.w = wire

    # ---- gates ---------------------------------------------------------------------------------
    def _enabled(self):
        need(self.w.saved_enabled, 'capability_off', 404)

    def _gate(self, s, dev):
        self._enabled()
        need(self.w.has_grant(s, dev, GRANT), 'forbidden', 403)

    @staticmethod
    def _map(s):
        m = s.setdefault('wire_saved_routes', {})
        need(isinstance(m, dict), 'ledger_unavailable', 503)
        return m

    # ---- dispatch (device API; caller holds ledger.lock and has authenticated `dev`) ---------------
    def handle(self, s, dev, method, path, h, raw, query):
        self._gate(s, dev)
        if path == LIST:
            need(method == 'GET', 'method_not_allowed', 405)
            return 200, self.list(s, dev, query), {}
        need(not query, 'bad_request')
        parts = path[len(SAVED):].split('/')
        if len(parts) == 1 and method == 'PUT':
            return self.create(s, dev, cuid(parts[0]), h, raw)
        if len(parts) == 2:
            sid = cuid(parts[0])
            if method == 'GET' and parts[1] == 'blob':
                return self.blob(s, sid, dev)
            if method == 'POST' and parts[1] in ('update', 'archive'):
                single_json(h)
                return 200, getattr(self, parts[1])(s, dev, sid, raw), {}
        raise WireError(404, 'not_found')

    # ---- create ----------------------------------------------------------------------------------
    def create(self, s, dev, intent, h, raw):
        w = self.w
        single_json(h)
        need(len(raw) <= MAX_JSON, 'body_too_large', 413)
        j = strict_json(raw, CREATE_FIELDS)
        need(cuid(j['intent_id']) == intent)
        req = cuid(j['request_id'])
        need(h.get('x-request-id') == req and req == intent_request_id(intent))
        integer(j['created_at_ms'])
        name = clean_name(j['name'])
        blob, geom = digest(j['blob_sha256']), digest(j['geometry_sha256'])
        if j['result_id'] is not None: cuid(j['result_id'])
        rid, rev = j['route_id'], j['revision']
        need((rid is None) == (rev is None))
        if rid is not None: cuid(rid); integer(rev, 1)
        if j['ride_session_id'] is not None:
            sid = cuid(j['ride_session_id'])
            # Context only. If it names a v2 session it must be ours; it is never changed or required.
            need(all(r.get('device') == dev for r in s['rides'].values() if r.get('session_id') == sid), 'forbidden', 403)
        saved = self._map(s)
        known = saved.get(intent)
        if known is not None and known['device_id'] != dev:
            raise WireError(409, 'intent_owned_by_other_device')
        raw_sha = sha(raw)

        def change():
            need(intent not in saved, 'idempotency_conflict', 409)
            need(len(saved) < MAX_SAVED, 'saved_capacity', 503)
            rrid, rrev, rec = self._resolve(s, dev, rid, rev, blob, geom)
            saved[intent] = {'saved_id': intent, 'device_id': dev, 'route_id': rrid, 'revision': rrev,
                             'blob_sha256': blob, 'geometry_sha256': geom, 'name': name,
                             'created_at_ms': j['created_at_ms'], 'saved_at_ms': w.clock_ms(), 'meta_version': 1,
                             'archived': False, 'profile': w.profile(s, dev), 'history': []}
            return {'ok': True, 'saved_id': intent, 'intent_id': intent, 'request_id': req, 'route_id': rrid,
                    'revision': rrev, 'blob_sha256': blob, 'geometry_sha256': geom, 'meta_version': 1, 'created': True}
        out = w._txn(s, dev, 'saved_create', req, raw_sha, change)
        if out['duplicate']:
            out['created'] = False
            return 200, out, {}
        return 201, out, {}

    def _resolve(self, s, dev, rid, rev, blob, geom):
        """Exact authorized pair for `dev`; never a global/foreign blob lookup, never a blob-store scan."""
        w = self.w
        if rid is None:
            rid, rev = self._unique_pair(s, dev, blob)
            rec = w._record(s, rid, rev)
        else:
            rec = w._allowed_revision(s, dev, rid, rev)        # 403 revision_not_authorized
        need((rec['blob_sha256'], rec['geometry_sha256']) == (blob, geom), 'revision_conflict', 409)
        data = w.ledger._checked_blob(rec)                      # real bytes; Conflict -> 503
        info = inspect_ntr(data)                                # Invalid -> 503
        need((info['blob_sha256'], info['geometry_sha256']) == (blob, geom), 'revision_conflict', 409)
        return rid, rev, rec

    @staticmethod
    def _unique_pair(s, dev, blob):
        reg = s['wire_registrations'].get(dev, {}).get(blob)
        if reg is not None:
            return reg['route_id'], reg['revision']
        pairs = {(d['route_id'], d['revision']) for d in s['deliveries'].values()
                 if d['device'] == dev and d['blob_sha256'] == blob}
        for rid, c in s.get('wire_candidates', {}).items():
            if c.get('device') == dev:
                rec = s['routes'].get(rid, {}).get('revisions', {}).get(str(c['revision']))
                if rec is not None and rec['blob_sha256'] == blob:
                    pairs.add((rid, c['revision']))
        need(pairs, 'blob_unknown', 422)
        need(len(pairs) == 1, 'ambiguous_revision', 409)
        return next(iter(pairs))

    # ---- read ------------------------------------------------------------------------------------
    def _item(self, s, e):
        rec = s['routes'][e['route_id']]['revisions'][str(e['revision'])]
        return {'saved_id': e['saved_id'], 'name': e['name'], 'revision': e['revision'], 'route_id': e['route_id'],
                'blob_sha256': e['blob_sha256'], 'geometry_sha256': e['geometry_sha256'],
                'distance_m': rec['distance_m'],
                'duration_s': rec['time_s_quantized'] if rec.get('time_known') else None,
                'archived': e['archived'], 'meta_version': e['meta_version'], 'saved_at_ms': e['saved_at_ms']}

    @staticmethod
    def _cursor_decode(c):
        need(isinstance(c, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,200}', c) is not None, 'bad_cursor')
        try:
            j = json.loads(base64.urlsafe_b64decode(c + '=' * (-len(c) % 4)))
            need(isinstance(j, list) and len(j) == 2 and type(j[0]) is int and j[0] >= 0)
            return j[0], cuid(j[1])
        except (ValueError, TypeError):
            raise WireError(400, 'bad_cursor') from None

    @staticmethod
    def _cursor_encode(key):
        return base64.urlsafe_b64encode(json.dumps(list(key), separators=(',', ':')).encode()).decode().rstrip('=')

    def list(self, s, dev, q):
        need(set(q) <= {'limit', 'cursor', 'include_archived'})
        need(all(isinstance(v, str) for v in q.values()))
        limit = 50
        if 'limit' in q:
            need(re.fullmatch(r'[0-9]{1,3}', q['limit']) is not None and 1 <= int(q['limit']) <= 100)
            limit = int(q['limit'])
        need(q.get('include_archived', '0') in ('0', '1'))
        inc = q.get('include_archived') == '1'
        after = self._cursor_decode(q['cursor']) if 'cursor' in q else None
        mine = [e for e in self._map(s).values() if e['device_id'] == dev and (inc or not e['archived'])]
        key = lambda e: (e['saved_at_ms'], e['saved_id'])
        mine.sort(key=key, reverse=True)
        if after is not None: mine = [e for e in mine if key(e) < after]
        page = mine[:limit]
        nxt = self._cursor_encode(key(page[-1])) if len(mine) > limit else None
        return {'ok': True, 'schema': 1, 'items': [self._item(s, e) for e in page], 'next_cursor': nxt}

    def blob(self, s, sid, dev=None):
        e = self._map(s).get(sid)
        need(e is not None and (dev is None or e['device_id'] == dev), 'not_found', 404)   # same 404 for foreign
        rec = self.w._record(s, e['route_id'], e['revision'])
        data = self.w.ledger._checked_blob(rec)                 # archived entries stay readable by their owner
        return 200, data, {'Content-Type': 'application/octet-stream', 'X-Route-Id': e['route_id'],
                           'X-Revision': str(e['revision']), 'X-Blob-Sha256': e['blob_sha256'],
                           'X-Geometry-Sha256': e['geometry_sha256']}

    # ---- explicit change (CAS); device and owner share one implementation ----------------------------
    def _entry(self, s, sid, dev):
        e = self._map(s).get(sid)
        need(e is not None and (dev is None or e['device_id'] == dev), 'not_found', 404)
        return e

    def update(self, s, dev, sid, raw, actor=None):
        w = self.w
        e = self._entry(s, sid, dev)
        j = strict_json(raw, UPDATE_FIELDS)
        req = cuid(j['request_id']); expected = integer(j['expected_meta_version'], 1)
        name = clean_name(j['name']); rid = cuid(j['route_id']); rev = integer(j['revision'], 1)
        blob, geom = digest(j['blob_sha256']), digest(j['geometry_sha256'])

        def change():
            need(not e['archived'], 'archived_saved', 409)
            if e['meta_version'] != expected:
                raise WireError(409, 'stale_saved_version', meta_version=e['meta_version'])
            need(len(e['history']) < MAX_HISTORY, 'saved_capacity', 503)
            _, _, rec = self._resolve(s, e['device_id'], rid, rev, blob, geom)
            e['history'].append({'route_id': e['route_id'], 'revision': e['revision'], 'blob_sha256': e['blob_sha256'],
                                 'geometry_sha256': e['geometry_sha256'], 'name': e['name'],
                                 'meta_version': e['meta_version'], 'replaced_at_ms': w.clock_ms()})
            e.update(route_id=rid, revision=rev, blob_sha256=blob, geometry_sha256=geom, name=name,
                     meta_version=e['meta_version'] + 1)
            return {'ok': True, 'saved_id': sid, 'request_id': req, 'route_id': rid, 'revision': rev,
                    'blob_sha256': blob, 'geometry_sha256': geom, 'name': name, 'meta_version': e['meta_version'],
                    'archived': False}
        return w._txn(s, actor or e['device_id'], 'saved_update', req, sha(canonical([sid, sha(raw)])), change)

    def archive(self, s, dev, sid, raw, actor=None):
        w = self.w
        e = self._entry(s, sid, dev)
        j = strict_json(raw, ARCHIVE_FIELDS)
        req = cuid(j['request_id']); expected = integer(j['expected_meta_version'], 1)
        need(type(j['archived']) is bool); flag = j['archived']

        def change():
            if e['meta_version'] != expected:
                raise WireError(409, 'stale_saved_version', meta_version=e['meta_version'])
            need(e['archived'] != flag, 'already_in_state', 409)
            if flag: need(not self._referenced(s, e), 'referenced', 409)   # restore is always allowed
            e['archived'] = flag; e['meta_version'] += 1                  # routes[...]['archived'] untouched
            return {'ok': True, 'saved_id': sid, 'request_id': req, 'archived': flag, 'meta_version': e['meta_version']}
        return w._txn(s, actor or e['device_id'], 'saved_archive', req, sha(canonical([sid, sha(raw)])), change)

    @staticmethod
    def _referenced(s, e):
        """Active ride or PENDING delivery of the exact revision (any device): conservative, reversible archive."""
        pair = (e['route_id'], e['revision'])
        for r in s['rides'].values():
            if not r['closed'] and (r['events'][-1]['route_id'], r['events'][-1]['revision']) == pair:
                return True
        return any(d['state'] == 'PENDING' and (d['route_id'], d['revision']) == pair for d in s['deliveries'].values())

    # ---- owner side (called from route_v2_integration.owner_http after owner authentication) -----------
    def owner_update(self, sid, raw):
        with self.w.ledger.lock:
            self._enabled()
            return self.update(self.w._load(), None, cuid(sid), raw, actor='owner')

    def owner_archive(self, sid, raw):
        with self.w.ledger.lock:
            self._enabled()
            return self.archive(self.w._load(), None, cuid(sid), raw, actor='owner')

    def owner_blob(self, sid):
        with self.w.ledger.lock:
            self._enabled()
            return self.blob(self.w._load(), cuid(sid))

    def owner_deliver(self, sid, raw):
        """Send the EXACT saved revision to an authorized device via the existing owner_enqueue."""
        j = strict_json(raw, ('request_id', 'device_id'), ('blob_sha256',))
        req, device = cuid(j['request_id']), uid(j['device_id'])
        with self.w.ledger.lock:
            self._enabled()
            e = self._entry(self.w._load(), cuid(sid), None)
            need(not e['archived'], 'archived_saved', 409)
            if 'blob_sha256' in j:
                need(digest(j['blob_sha256']) == e['blob_sha256'], 'revision_conflict', 409)
            return self.w.owner_enqueue(req, device, e['route_id'], e['revision'])

    def rows(self, s, include_test=False):
        out = []
        for e in sorted(self._map(s).values(), key=lambda x: (x['saved_at_ms'], x['saved_id'])):
            if e.get('profile') == 'test' and not include_test: continue
            r = self._item(s, e)
            r.update(device_id=e['device_id'], profile=e.get('profile', 'normal'), in_use=self._referenced(s, e),
                     history_len=len(e['history']))
            out.append(r)
        return out

    # ---- ONLINE provisioning: test profile device and normal-device grant (owner only) -----------------
    def issue_test(self, raw):
        w = self.w
        j = strict_json(raw, ('request_id', 'label'))
        req = cuid(j['request_id']); label = clean_label(j['label'])
        box = {}
        with w.ledger.lock:
            s = w._load()

            def change():
                need(sum(1 for r in s['wire_devices'].values() if r.get('profile') == 'test') < MAX_TEST_DEVICES,
                     'test_device_limit', 409)
                dev, token = new_id(), secrets.token_urlsafe(32)
                s['wire_devices'][dev] = {'enabled': True, 'token_sha256': sha(token.encode('ascii')),
                                          'grants': [GRANT], 'profile': 'test', 'label': label,
                                          'created_at_ms': w.clock_ms()}
                box['token'] = token
                return {'ok': True, 'device_id': dev, 'label': label, 'profile': 'test', 'status': 'issued'}
            out = w._txn(s, 'owner', 'issue_test', req, sha(raw), change)
        if out['duplicate']: out['status'] = 'token_already_issued'   # the plaintext was shown once, never stored
        else: out['token'] = box['token']
        return out

    def rotate_test(self, raw):
        w = self.w
        j = strict_json(raw, ('request_id', 'device_id'))
        req = cuid(j['request_id']); dev = cuid(j['device_id'])
        box = {}
        with w.ledger.lock:
            s = w._load()

            def change():
                rec = s['wire_devices'].get(dev)
                need(rec is not None and rec.get('profile') == 'test', 'unknown_device', 404)
                token = secrets.token_urlsafe(32)
                s['wire_devices'][dev] = dict(rec, enabled=True, token_sha256=sha(token.encode('ascii')))
                box['token'] = token
                return {'ok': True, 'device_id': dev, 'profile': 'test', 'status': 'rotated'}
            out = w._txn(s, 'owner', 'rotate_test', req, sha(raw), change)
        if out['duplicate']: out['status'] = 'token_already_issued'
        else: out['token'] = box['token']
        return out

    def save_grant(self, raw):
        w = self.w
        j = strict_json(raw, ('request_id', 'device_id', 'enabled'))
        req = cuid(j['request_id']); dev = cuid(j['device_id']); need(type(j['enabled']) is bool)
        with w.ledger.lock:
            s = w._load()

            def change():
                rec = s['wire_devices'].get(dev)
                need(rec is not None, 'unknown_device', 404)
                need(rec.get('profile') != 'test', 'test_profile_fixed', 409)   # test grant is fixed; revoke instead
                g = [x for x in (rec.get('grants') or []) if x != GRANT]
                rec['grants'] = g + [GRANT] if j['enabled'] else g
                return {'ok': True, 'device_id': dev, 'enabled': j['enabled']}
            return w._txn(s, 'owner', 'save_grant', req, sha(raw), change)

    def test_library(self):
        with self.w.ledger.lock:
            s = self.w._load()
            devs = [{'device_id': d, 'label': r.get('label'), 'enabled': bool(r.get('enabled'))}
                    for d, r in sorted(s['wire_devices'].items()) if r.get('profile') == 'test']
            ids = {d['device_id'] for d in devs}
            routes = [{'route_id': rid, 'head': r['head'], 'archived': r['archived']}
                      for rid, r in sorted(s['routes'].items()) if r.get('profile') == 'test']
            return {'ok': True, 'schema': 1, 'profile': 'test', 'devices': devs, 'routes': routes,
                    'saved': [x for x in self.rows(s, include_test=True) if x['device_id'] in ids]}
