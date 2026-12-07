"""P1 wire candidate. Single owner, private state; no legacy writes or automatic GC.
Not enabled on the HA HTTP listener. Caller must establish verified HTTPS transport.
"""
from __future__ import annotations
import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import uuid
from pathlib import Path
from route_integrity import (RouteLedger, Invalid, Conflict, canonical, sha,
                             inspect_ntr, atomic_bytes, HEX, MAX_BLOB, TERMINAL)

CAPABILITIES = ['route_artifact_v1', 'delivery_revision_v1', 'ride_event_seq_v1', 'server_identity_v1']
SOURCES = {'local', 'ha', 'import', 'legacy', 'unknown'}
MAX_JSON = 256 * 1024
# Provisional defensive limits. Refuse writes, never silently prune references.
MAX_LEDGER = 64 * 1024 * 1024
MAX_ARTIFACT_BYTES = 2 * 1024**3
PREFIX = '/api/nav/v2/'

class WireError(Exception):
    def __init__(self, status, code, **extra):
        super().__init__(code)
        self.status, self.code, self.extra = status, code, extra


def need(ok, code='bad_request', status=400):
    if not ok:
        raise WireError(status, code)


def uid(x):
    try:
        need(isinstance(x, str) and len(x) in (32, 36))
        u = uuid.UUID(x)
        need(x in (u.hex, str(u)))
        return x
    except (ValueError, AttributeError, TypeError):
        raise WireError(400, 'bad_request') from None


def digest(x):
    need(isinstance(x, str) and HEX.fullmatch(x) is not None)
    return x


def integer(x, minimum=0):
    need(type(x) is int and minimum <= x <= 2**63-1)
    return x


def strict_json(raw, required, optional=()):
    need(len(raw) <= MAX_JSON, 'body_too_large', 413)
    def pairs(xs):
        out = {}
        for k, v in xs:
            need(k not in out)
            out[k] = v
        return out
    try:
        j = json.loads(raw.decode('utf-8'), object_pairs_hook=pairs,
                       parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (UnicodeError, ValueError, RecursionError):
        raise WireError(400, 'bad_request') from None
    need(isinstance(j, dict) and set(required) <= j.keys() and j.keys() <= set(required) | set(optional))
    return j


def new_id():
    return str(uuid.uuid4())


class WireService:
    def __init__(self, root, *, initialize_identity=True):
        self.features = None
        # R8.2: explicit opt-in, set by the integration from configuration. Default off.
        self.saved_enabled = False
        self.saved = None
        self.clock_ms = lambda: int(time.time()*1000)
        self.root = Path(root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        # One process owns the entire ledger, including token administration.
        self._lease = (self.root / '.owner.lock').open('a+b')
        try:
            fcntl.flock(self._lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.ledger = RouteLedger(self.root)
            # Initialize once inside the exclusive owner lease. The ID is part of
            # the same atomic ledger as devices, routes and sessions, not an URL.
            with self.ledger.lock:
                state = self.ledger._load()
                if initialize_identity and 'wire_server_id' not in state:
                    state['wire_server_id'] = new_id()
                    self._save(state)
                try:
                    self.server_id = self._validate_server_id(state) if 'wire_server_id' in state else None
                except WireError as e:
                    raise ValueError('invalid persisted server identity') from e
        except BaseException:
            self._lease.close()
            raise

    def close(self):
        with self.ledger.lock:
            self._lease.close()

    @staticmethod
    def _validate_server_id(state):
        value = state.get('wire_server_id')
        try:
            valid = isinstance(value, str) and str(uuid.UUID(value)) == value and uuid.UUID(value).version == 4
        except (ValueError, TypeError, AttributeError):
            valid = False
        # Never silently replace a malformed identity.
        need(valid, 'ledger_unavailable', 503)
        return value

    def _load(self):
        need(not self._lease.closed, 'service_closed', 503)
        need(self.ledger.path.stat().st_size <= MAX_LEDGER, 'ledger_capacity', 503)
        s = self.ledger._load()
        observed = self._validate_server_id(s) if 'wire_server_id' in s else None
        need(observed == self.server_id, 'ledger_unavailable', 503)
        for k in ('wire_devices', 'wire_registrations', 'wire_saved_routes'):
            s.setdefault(k, {})
            need(isinstance(s[k], dict), 'ledger_unavailable', 503)
        return s

    def _save(self, s):
        raw = canonical(s)
        need(len(raw) <= MAX_LEDGER, 'ledger_capacity', 503)
        atomic_bytes(self.ledger.path, raw)

    def _auth(self, s, authorization, secure):
        need(secure, 'https_required', 403)
        need(isinstance(authorization, str) and re.fullmatch(r'Bearer [A-Za-z0-9_-]{43}', authorization) is not None,
             'unauthorized', 401)
        got = sha(authorization[7:].encode('ascii'))
        for dev, rec in s['wire_devices'].items():
            if rec['enabled'] and hmac.compare_digest(got, rec['token_sha256']):
                return dev
        raise WireError(401, 'unauthorized')

    def authenticate(self, authorization, secure):
        with self.ledger.lock:
            return self._auth(self._load(), authorization, secure)

    def owner_issue(self, device=None, rotate=False):
        """Owner-only local operation, not a network endpoint. Return token ONCE."""
        device = new_id() if device is None else uid(device)
        with self.ledger.lock:
            s = self._load(); prior = s['wire_devices'].get(device)
            need((prior is not None) == rotate, 'device_exists_or_missing', 409)
            secret = secrets.token_urlsafe(32)
            # Rotation keeps grants, profile and label; only the credential changes.
            s['wire_devices'][device] = dict(prior or {}, enabled=True, token_sha256=sha(secret.encode('ascii')))
            self._save(s)
            return device, secret

    def owner_revoke(self, device):
        with self.ledger.lock:
            s = self._load(); rec = s['wire_devices'].get(uid(device))
            need(rec is not None, 'not_found', 404)
            rec['enabled'] = False; self._save(s)

    @staticmethod
    def profile(s, dev):
        rec = s['wire_devices'].get(dev) or {}
        return 'test' if rec.get('profile') == 'test' else 'normal'

    @staticmethod
    def has_grant(s, dev, grant):
        g = (s['wire_devices'].get(dev) or {}).get('grants')
        return isinstance(g, list) and grant in g

    def _txn(self, s, actor, action, request, raw_digest, mutate):
        key = sha(canonical([actor, 'wire/'+action, uid(request)]))
        prior = s['requests'].get(key)
        if prior is not None:
            need(prior['payload_sha256'] == raw_digest, 'idempotency_conflict', 409)
            return dict(prior['result'], duplicate=True)
        result = mutate()
        s['requests'][key] = {'payload_sha256': raw_digest, 'result': result}
        self._save(s)
        return dict(result, duplicate=False)

    def _record(self, s, rid, rev):
        try:
            return self.ledger._revision(s, uid(rid), integer(rev, 1))
        except Conflict:
            raise WireError(409, 'unknown_revision') from None

    def _allowed_revision(self, s, dev, rid, rev):
        registered = any((r['route_id'],r['revision'])==(rid,rev) for r in s['wire_registrations'].get(dev,{}).values())
        delivered = any((d['device'], d['route_id'], d['revision']) == (dev, rid, rev) for d in s['deliveries'].values())
        candidate=s.get('wire_candidates',{}).get(rid,{})
        proposed=(candidate.get('device'),candidate.get('revision'))==(dev,rev)
        need(delivered or registered or proposed, 'revision_not_authorized', 403)
        return self._record(s, rid, rev)

    def _write_blob(self, blob, info):
        p = self.ledger.blobs / (info['blob_sha256'] + '.ntr')
        if p.exists():
            need(p.is_file() and not p.is_symlink() and sha(p.read_bytes()) == info['blob_sha256'], 'blob_corrupt', 503)
        else:
            total = sum(x.stat().st_size for x in self.ledger.blobs.glob('*.ntr') if x.is_file())
            need(total + len(blob) <= MAX_ARTIFACT_BYTES, 'artifact_capacity', 503)
            atomic_bytes(p, blob)

    def _revision_new(self, s, blob, info, source, category, rid, expected_head, request):
        r = s['routes'].get(rid, {'head': 0, 'revisions': {}, 'category': category, 'archived': False})
        need(r['head'] == expected_head and not r['archived'], 'stale_head', 409)
        need(r['category'] != 'saved' or category == 'saved', 'saved_route_downgrade', 409)
        self._write_blob(blob, info)
        rev = expected_head+1
        rec = dict(info, route_id=rid, revision=rev, source=source,
                   name=blob[30:70].split(b'\0',1)[0].decode('utf-8','replace'), map_generation=None,
                   active_generation=None, road_classes=None, request_id=request, created_ns=time.time_ns())
        r['head'] = rev; r['revisions'][str(rev)] = rec; s['routes'][rid] = r
        return rec

    def owner_save(self, request, blob, route_id, expected_head=0, source='ha'):
        """Owner-side primitive for later HA planner integration; no legacy mirror writes."""
        uid(route_id); integer(expected_head); need(source in SOURCES)
        info = inspect_ntr(blob)
        with self.ledger.lock:
            s = self._load()
            return self._txn(s, 'owner', 'save', request, sha(canonical([route_id, expected_head, source, info['blob_sha256']])),
                 lambda: dict(ok=True, **self._revision_new(s, blob, info, source, 'saved', route_id, expected_head, request)))

    def owner_enqueue(self, request, device, route_id, revision):
        uid(device); uid(route_id); integer(revision, 1)
        with self.ledger.lock:
            s = self._load()
            def change():
                need(s['wire_devices'].get(device, {}).get('enabled'), 'unknown_device', 404)
                rec = self._record(s, route_id, revision)
                need(not s['routes'][route_id]['archived'], 'archived_route', 409)
                # Test profile never receives normal routes and vice versa (fail closed).
                need(self.profile(s, device) == s['routes'][route_id].get('profile', 'normal'), 'profile_mismatch', 403)
                self.ledger._checked_blob(rec)
                old = s['pending'].get(device)
                if old: s['deliveries'][old]['state'] = 'SUPERSEDED'
                did = new_id()
                d = dict(delivery_id=did, device=device, route_id=route_id, revision=revision,
                         blob_sha256=rec['blob_sha256'], geometry_sha256=rec['geometry_sha256'], state='PENDING')
                s['deliveries'][did] = d; s['pending'][device] = did
                return {'ok': True, 'delivery': self._public_delivery(d)}
            return self._txn(s, 'owner', 'enqueue', request, sha(canonical([device, route_id, revision])), change)

    def owner_revision_blob(self, route_id, revision):
        """R8.2.1: owner-only read of the EXACT bytes of one v2 artifact revision (normal profile only; archived
        revisions stay readable). The same 404 for unknown, foreign-profile and missing revisions."""
        uid(route_id); integer(revision, 1)
        with self.ledger.lock:
            s = self._load()
            r = s['routes'].get(route_id)
            need(r is not None and r.get('profile', 'normal') != 'test' and str(revision) in r['revisions'], 'not_found', 404)
            rec = r['revisions'][str(revision)]
            data = self.ledger._checked_blob(rec)
            return 200, data, {'Content-Type': 'application/octet-stream', 'X-Route-Id': route_id, 'X-Revision': str(revision),
                               'X-Blob-Sha256': rec['blob_sha256'], 'X-Geometry-Sha256': rec['geometry_sha256']}

    def owner_revision_deliver(self, route_id, revision, raw):
        """R8.2.1: deliver the EXACT revision (blob SHA is a required CAS) via the existing owner_enqueue,
        which enforces the profile pairing (normal artifact never reaches a test device)."""
        j = strict_json(raw, ('request_id', 'device_id', 'blob_sha256'))
        req, device, want = uid(j['request_id']), uid(j['device_id']), digest(j['blob_sha256'])
        uid(route_id); integer(revision, 1)
        with self.ledger.lock:
            s = self._load()
            r = s['routes'].get(route_id)
            need(r is not None and r.get('profile', 'normal') != 'test' and str(revision) in r['revisions'], 'not_found', 404)
            need(r['revisions'][str(revision)]['blob_sha256'] == want, 'revision_conflict', 409)
            return self.owner_enqueue(req, device, route_id, revision)

    def owner_expire(self, request, device, delivery_id):
        """Explicit owner-side expiry, no TTL and no automatic deletion."""
        uid(device); uid(delivery_id)
        with self.ledger.lock:
            s = self._load()
            def change():
                d = self._delivery(s, device, delivery_id)
                need(d['state']=='PENDING' and s['pending'].get(device)==delivery_id, 'obsolete_delivery',409)
                d.update(state='EXPIRED', settled_ns=time.time_ns())
                s['pending'].pop(device,None)
                return {'ok':True,'delivery':self._public_delivery(d)}
            return self._txn(s,'owner','expire',request,sha(canonical([device,delivery_id])),change)

    def owner_archive(self, request, route_id, expected_head, archived):
        uid(route_id); integer(expected_head,1); need(type(archived) is bool)
        with self.ledger.lock:
            s=self._load()
            def change():
                route=s['routes'].get(route_id)
                need(route is not None and route['head']==expected_head,'stale_head',409)
                if archived:
                    need(not any(d['route_id']==route_id and d['state']=='PENDING' for d in s['deliveries'].values()),'pending_delivery',409)
                    need(not any(not ride['closed'] and ride['events'][-1]['route_id']==route_id for ride in s['rides'].values()),'active_ride',409)
                route['archived']=archived
                return {'ok':True,'route_id':route_id,'head':expected_head,'archived':archived}
            return self._txn(s,'owner','archive',request,sha(canonical([route_id,expected_head,archived])),change)

    def owner_library(self):
        """Read-only sections of the v2 ledger; legacy inventory remains separate.
        No route is automatically deleted or reclassified by this view.
        """
        with self.ledger.lock:
            s=self._load()
            out={k:[] for k in ('saved','in_use','review','technical','archive','ride_history')}
            normal=lambda rid:s['routes'][rid].get('profile','normal')!='test'
            active={(r['events'][-1]['route_id'],r['events'][-1]['revision']) for r in s['rides'].values() if not r['closed'] and r.get('profile')!='test'}
            pending={(d['route_id'],d['revision']) for d in s['deliveries'].values() if d['state']=='PENDING' and normal(d['route_id'])}
            def row(rid,rev):
                r=s['routes'][rid];rec=r['revisions'][str(rev)]
                return {'route_id':rid,'revision':rev,'category':r['category'],'archived':r['archived'],
                        'blob_sha256':rec['blob_sha256'],'geometry_sha256':rec['geometry_sha256'],'distance_m':rec['distance_m'],
                        'name':rec.get('name') or rid}
            for rid,r in sorted(s['routes'].items()):
                if r.get('profile')=='test':continue
                out['archive' if r['archived'] else r['category']].append(row(rid,r['head']))
            for rid,rev in sorted(active|pending):out['in_use'].append(row(rid,rev))
            out['ride_history']=[x for x in s['rides'].values() if x.get('profile')!='test']
            return {'schema':1,'sections':out,'deletion_allowed':False,'legacy_included':False}

    @staticmethod
    def _public_delivery(d):
        return {k:v for k,v in d.items() if k != 'device'}

    def _delivery(self, s, dev, did):
        d = s['deliveries'].get(uid(did))
        need(d is not None and d['device']==dev, 'delivery_not_found', 404)
        return d

    def _state(self, s, dev):
        sk = s['active'].get(dev)
        session = s['rides'].get(sk) if sk else None
        last = session['events'][-1] if session else {}
        r = {'device_epoch': s['device_epochs'].get(dev,0), 'active_session_id': session['session_id'] if session else None,
             'last_seq': last.get('seq',0), 'route_id': last.get('route_id'), 'revision': last.get('revision'),
             'blob_sha256': last.get('blob_sha256')}
        return dict(ok=True, **r, state_version=sha(canonical(r)))

    def _state_conflict(self, s, dev, code):
        extra = self._state(s, dev); extra.pop('ok')
        raise WireError(409, code, **extra)

    def _register(self, s, dev, path_hash, headers, raw):
        need(len(raw) <= MAX_BLOB, 'body_too_large', 413)
        need(headers.get('content-type','').split(';')[0].strip().lower() == 'application/octet-stream', 'bad_content_type', 415)
        req = uid(headers.get('x-request-id')); result_id = uid(headers.get('x-result-id'))
        source = headers.get('x-route-source'); need(isinstance(source,str) and source in SOURCES)
        g, a = digest(headers.get('x-geometry-sha256')), digest(headers.get('x-axis-sha256'))
        try:
            info = inspect_ntr(raw)
        except Invalid:
            raise WireError(400, 'bad_ntr') from None
        need(info['blob_sha256'] == digest(path_hash), 'blob_mismatch')
        need(info['geometry_sha256'] == g, 'geometry_mismatch')
        need(info['axis_sha256'] == a, 'axis_mismatch')
        def change():
            mapping = s['wire_registrations'].setdefault(dev, {})
            prev = mapping.get(path_hash)
            if prev is None:
                rec = self._revision_new(s, raw, info, source, 'technical', new_id(), 0, req)
                prev = mapping[path_hash] = {'route_id':rec['route_id'], 'revision':rec['revision']}
                if self.profile(s, dev) == 'test': s['routes'][rec['route_id']]['profile'] = 'test'
            else: self.ledger._checked_blob(self._record(s, prev['route_id'], prev['revision']))
            return dict(ok=True, **prev, blob_sha256=path_hash, geometry_sha256=g, axis_sha256=a)
        already = path_hash in s['wire_registrations'].get(dev,{})
        result = self._txn(s, dev, 'register', req, sha(canonical([path_hash,g,a,result_id,source])), change)
        if already: result['duplicate'] = True
        return result

    def _ack(self, s, dev, raw):
        j = strict_json(raw, ('request_id','delivery_id','route_id','revision','blob_sha256','geometry_sha256','state','client_ts_ms'), ('failure','result_id'))
        did, rid, rev = uid(j['delivery_id']), uid(j['route_id']), integer(j['revision'],1)
        b,g = digest(j['blob_sha256']),digest(j['geometry_sha256']); state = j['state']
        need(state in ('APPLIED','FAILED','CANCELLED','SUPERSEDED')); integer(j['client_ts_ms'])
        failure = j.get('failure'); need(failure is None or isinstance(failure,str) and len(failure)<=128)
        if j.get('result_id') is not None: uid(j['result_id'])
        if state=='APPLIED': need(j.get('result_id') is not None and failure is None)
        def change():
            d = s['deliveries'].get(did)
            need(d is not None and (d['device'],d['route_id'],d['revision'],d['blob_sha256'],d['geometry_sha256']) == (dev,rid,rev,b,g), 'delivery_identity_mismatch',409)
            need(d['state'] not in TERMINAL and s['pending'].get(dev)==did,'obsolete_delivery',409)
            if state=='APPLIED': self.ledger._checked_blob(self._record(s,rid,rev))
            d.update(state=state, failure=failure, result_id=j.get('result_id'), client_ts_ms=j['client_ts_ms'], settled_ns=time.time_ns())
            s['pending'].pop(dev,None)
            return {'ok':True,'delivery':self._public_delivery(d)}
        return self._txn(s,dev,'ack',j['request_id'],sha(raw),change)

    def _event(self,s,dev,raw):
        j=strict_json(raw,('request_id','session_id','session_generation','seq','kind','route_id','revision','blob_sha256','result_id','source','client_ts_ms'))
        sid=uid(j['session_id']); gen=integer(j['session_generation'],1); seq=integer(j['seq'],1)
        kind=j['kind']; need(kind in ('start','route_changed','end'))
        rid=uid(j['route_id']); rev=integer(j['revision'],1); b=digest(j['blob_sha256'])
        uid(j['result_id']); need(isinstance(j['source'],str) and j['source'] in SOURCES); integer(j['client_ts_ms'])
        sk=sha(canonical([dev,sid]))
        def change():
            session=s['rides'].get(sk); epoch=s['device_epochs'].get(dev,0)
            if kind=='start':
                if gen!=epoch+1: self._state_conflict(s,dev,'stale_generation')
                if dev in s['active']: self._state_conflict(s,dev,'active_session')
                if session is not None: self._state_conflict(s,dev,'stale_session')
                if seq!=1: self._state_conflict(s,dev,'out_of_order')
            else:
                if session is None: self._state_conflict(s,dev,'stale_session')
                if session['closed']: self._state_conflict(s,dev,'session_closed')
                if session['generation']!=gen or s['active'].get(dev)!=sk: self._state_conflict(s,dev,'stale_session')
                if seq!=len(session['events'])+1: self._state_conflict(s,dev,'out_of_order')
                if kind=='end' and (session['events'][-1]['route_id'], session['events'][-1]['revision'])!=(rid,rev):
                    self._state_conflict(s,dev,'end_revision_mismatch')
            rec=self._allowed_revision(s,dev,rid,rev)
            need(rec['blob_sha256']==b,'ride_digest_mismatch',409)
            self.ledger._checked_blob(rec)
            # A late event describes an already installed artifact; archive status never erases historical evidence.
            if kind=='start':
                session={'device':dev,'session_id':sid,'generation':gen,'closed':False,'events':[]}
                if self.profile(s,dev)=='test':session['profile']='test'
                s['rides'][sk]=session;s['active'][dev]=sk;s['device_epochs'][dev]=gen
            ev={k:v for k,v in j.items() if k!='request_id'}
            ev['received_ns']=time.time_ns(); session['events'].append(ev)
            if kind=='end': session['closed']=True;session['close_reason']='end';s['active'].pop(dev,None)
            return {'ok':True,'event':ev,'device_epoch':s['device_epochs'][dev]}
        return self._txn(s,dev,'ride_event',j['request_id'],sha(raw),change)

    def _reconcile(self,s,dev,raw):
        j=strict_json(raw,('request_id','known_generation','expected_device_epoch','expected_active_session_id','expected_state_version','reason'))
        integer(j['known_generation']);integer(j['expected_device_epoch']);digest(j['expected_state_version'])
        if j['expected_active_session_id'] is not None: uid(j['expected_active_session_id'])
        need(isinstance(j['reason'],str) and 0<len(j['reason'])<=128)
        def change():
            now=self._state(s,dev)
            if (now['device_epoch'],now['active_session_id'],now['state_version'])!=(j['expected_device_epoch'],j['expected_active_session_id'],j['expected_state_version']):
                self._state_conflict(s,dev,'state_changed')
            sk=s['active'].pop(dev,None)
            if sk:
                session=s['rides'][sk];session.update(closed=True,close_reason='ABANDONED',abandoned_ns=time.time_ns(),reconcile_reason=j['reason'])
            after=self._state(s,dev)
            return dict(ok=True,device_epoch=after['device_epoch'],abandoned_session_id=now['active_session_id'],state_version=after['state_version'])
        return self._txn(s,dev,'reconcile',j['request_id'],sha(raw),change)

    def capabilities(self, dev=None):
        """Per-device capabilities are advertised only after auth: pass the AUTHENTICATED dev id.
        saved_route_v1 needs the saved flag AND the routes:save grant; never in an anonymous ping."""
        caps=[x for x in CAPABILITIES if x!='server_identity_v1' or self.server_id is not None]
        if self.features is not None:
            caps.append('route_candidate_v1')
            if self.features.traffic_enabled:caps.append('traffic_advisory_v1')
        if dev is not None and self.saved_enabled and self.saved is not None:
            with self.ledger.lock:
                s=self._load()
                if s['wire_devices'].get(dev,{}).get('enabled') and self.has_grant(s,dev,'routes:save'):caps.append('saved_route_v1')
        return caps

    def handle(self, method, path, headers, raw=b'', *, secure=False, query=None):
        """Returns status, body (dict or bytes), response headers. No raw secrets in errors."""
        if self.features is not None and (path==PREFIX+'route/candidate' or path.startswith(PREFIX+'route/candidate/') or path==PREFIX+'traffic/advisory'):
            return self.features.handle(method,path,headers,raw,secure)
        h={k.lower():v for k,v in headers.items()}
        with self.ledger.lock:
            try:
                s=self._load();dev=self._auth(s,h.get('authorization'),secure)
                if method=='GET' and path=='/api/nav/ping':
                    return 200,{'ok':True,'api':2,'capabilities':self.capabilities(dev)},{}
                if method=='GET' and path==PREFIX+'identity':
                    # No owner fields, token hash, addresses or other devices.
                    need(self.server_id is not None, 'v2_unavailable', 503)
                    out={'ok':True,'identity_version':1,'server_id':self.server_id,'device_id':dev}
                    if self.saved_enabled and self.saved is not None:
                        out['capabilities']=self.capabilities(dev)
                    if self.profile(s,dev)=='test':out['profile']='test'
                    return 200,out,{}
                if method=='GET' and path==PREFIX+'delivery':
                    did=s['pending'].get(dev);d=s['deliveries'].get(did) if did else None
                    out=None
                    if d:
                        rec=self._record(s,d['route_id'],d['revision']);blob=self.ledger._checked_blob(rec)
                        out=dict(self._public_delivery(d),name=blob[30:70].split(b'\0',1)[0].decode('utf-8','replace'),km=round(rec['distance_m']/1000,1))
                    return 200,{'ok':True,'delivery':out},{}
                if method=='GET' and path.startswith(PREFIX+'delivery/') and path.endswith('/blob'):
                    d=self._delivery(s,dev,path[len(PREFIX+'delivery/'):-5]);need(d['state']=='PENDING' and s['pending'].get(dev)==d['delivery_id'],'obsolete_delivery',410)
                    rec=self._record(s,d['route_id'],d['revision']);blob=self.ledger._checked_blob(rec)
                    return 200,blob,{'Content-Type':'application/octet-stream','X-Route-Id':d['route_id'],'X-Revision':str(d['revision']),'X-Blob-Sha256':d['blob_sha256'],'X-Geometry-Sha256':d['geometry_sha256']}
                if self.saved is not None and (path==PREFIX+'saved-routes' or path.startswith(PREFIX+'saved-route/')):
                    return self.saved.handle(s,dev,method,path,h,raw,query or {})
                if method=='PUT' and path.startswith(PREFIX+'route/'):
                    return 200,self._register(s,dev,path[len(PREFIX+'route/'):],h,raw),{}
                if method=='GET' and path==PREFIX+'ride/state': return 200,self._state(s,dev),{}
                if method=='POST':
                    need(h.get('content-type','').split(';')[0].strip().lower()=='application/json','bad_content_type',415)
                    if path==PREFIX+'delivery/ack': return 200,self._ack(s,dev,raw),{}
                    if path==PREFIX+'ride/event': return 200,self._event(s,dev,raw),{}
                    if path==PREFIX+'ride/reconcile': return 200,self._reconcile(s,dev,raw),{}
                raise WireError(404,'not_found')
            except WireError as e:
                return e.status,dict(ok=False,code=e.code,**e.extra),{}
            except Invalid:
                # Invalid persisted data never passes as empty. Upload validation is handled separately.
                return 503,{'ok':False,'code':'ledger_unavailable'},{}
            except (Conflict,OSError,KeyError,TypeError,ValueError,AttributeError):
                return 503,{'ok':False,'code':'ledger_unavailable'},{}
