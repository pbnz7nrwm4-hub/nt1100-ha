"""P1 candidate: immutable NTR1 revisions, deliveries and measured-ride references.
Not wired into Nav/navapi yet. One instance, one owning process, dedicated data root.
No migration, expiry, automatic removal or production deployment. Python stdlib only.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import struct
import tempfile
import threading
import time
import uuid
from pathlib import Path

HEADER = struct.Struct('<4sBBHIIIHHHHH40s')
POINT = struct.Struct('<iiIH')
MAX_POINTS = 200_000  # existing native ntrParse limit
MAX_BLOB = 16 * 1024 * 1024  # candidate defensive ceiling; not a new native format limit
TOKEN = re.compile(r'[A-Za-z0-9._:-]{1,128}\Z')
HEX = re.compile(r'[0-9a-f]{64}\Z')
SOURCES = {'local', 'ha', 'import', 'legacy', 'simulation', 'unknown'}
TERMINAL = {'APPLIED', 'FAILED', 'CANCELLED', 'EXPIRED', 'SUPERSEDED'}
CLASSES = {'saved', 'technical', 'review'}


class Invalid(ValueError):
    pass


class Conflict(RuntimeError):
    pass


def require(ok, message):
    if not ok:
        raise Invalid(message)


def token(x):
    require(isinstance(x, str) and TOKEN.fullmatch(x) is not None, 'invalid identifier')
    return x


def canonical(x):
    return json.dumps(x, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
                      allow_nan=False).encode('utf-8')


def sha(b):
    return hashlib.sha256(b).hexdigest()


def inspect_ntr(blob):
    """Strict admission for NEW revisions only. Legacy reader is not replaced.
    geometry_sha256 = SHA256 of ordered signed int32 LE lat/lon pairs (no header).
    axis_sha256 = SHA256 of entire ordered 14-byte point records.
    """
    require(isinstance(blob, bytes) and HEADER.size <= len(blob) <= MAX_BLOB, 'NTR size')
    magic, ver, variant, nwp, legacy_id, legacy_ver, n, nt, nl, nc, nw, reserved, _ = HEADER.unpack_from(blob)
    require(magic == b'NTR1' and ver == 1, 'NTR magic/version')
    require(2 <= n <= MAX_POINTS and variant <= 5, 'NTR point count/variant')
    require(len(blob) == HEADER.size + n*14 + nt*40 + nl*8 + nc*8 + nw*12 + nwp*40,
            'NTR exact length')
    point_bytes = memoryview(blob)[HEADER.size:HEADER.size+n*14]
    h = hashlib.sha256()
    last_d = last_t = 0
    first = last = None
    for i, (lat, lon, d, t) in enumerate(POINT.iter_unpack(point_bytes)):
        require(-90_000_000 <= lat <= 90_000_000 and -180_000_000 <= lon <= 180_000_000,
                'NTR coordinates')
        require(d >= last_d and t >= last_t, 'NTR nonmonotone axes')
        if i == 0:
            require(d == 0 and t == 0, 'NTR nonzero origin')
            first = [lat, lon]
        last = [lat, lon]
        h.update(struct.pack('<ii', lat, lon))
        last_d, last_t = d, t
    off = HEADER.size + n*14
    waypoints = []
    for count, stride, kind in [(nt,40,'turn'),(nl,8,'limit'),(nc,8,'camera'),(nw,12,'weather'),(nwp,40,'via')]:
        prev = -1
        for _ in range(count):
            idx = struct.unpack_from('<I', blob, off)[0]
            require(idx < n, 'NTR section index')
            if kind == 'via':
                k, leg = struct.unpack_from('<BB', blob, off+4)
                require(idx >= prev and leg <= 4, 'NTR via order/profile')
                waypoints.append({'idx': idx, 'kind': k, 'leg': leg})
                prev = idx
            off += stride
    return {'blob_sha256':sha(blob), 'geometry_sha256':h.hexdigest(), 'axis_sha256':sha(point_bytes),
            'points':n, 'distance_m':last_d, 'time_s_quantized':last_t*10,
            'time_saturated':last_t == 65535, 'time_known':last_t > 0 and last_t < 65535,
            'start':first, 'goal':last, 'waypoints':waypoints, 'variant':variant,
            'legacy_id':legacy_id, 'legacy_version':legacy_ver}


def atomic_bytes(path, data):
    """Same-directory stage, fsync, atomic replace, fsync parent (POSIX)."""
    fd, tmp = tempfile.mkstemp(prefix='.stage-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
        dfd = os.open(path.parent, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
        try: os.fsync(dfd)
        finally: os.close(dfd)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)


class RouteLedger:
    """Candidate repository. Call from authenticated owner adapter, never directly from HTTP.
    Session/device IDs are authenticated by caller. Holds RLock within one owner instance;
    external/process locking and legacy integration are separate P1 gates.
    Blob written before index commit: failure can leave harmless, protected orphan bytes.
    Index corruption fails closed; referenced blob checked on read and before delivery/ride.
    No silent empty index fallback. A missing blob is also reported by usage().
    """
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.blobs = self.root/'blobs'
        self.blobs.mkdir(mode=0o700, exist_ok=True)
        self.path = self.root/'ledger.json'
        self.lock = threading.RLock()
        if not self.path.exists():
            require(not any(self.blobs.iterdir()), 'missing index with existing blobs; restore required')
            atomic_bytes(self.path, canonical({'schema':1,'routes':{},'deliveries':{},'pending':{},
                'rides':{},'active':{},'device_epochs':{},'requests':{}}))
        self._load()

    def _load(self):
        try:
            s = json.loads(self.path.read_bytes())
        except (OSError, ValueError) as e:
            raise Conflict('ledger unavailable; restore required') from e
        require(s.get('schema') == 1 and all(isinstance(s.get(k),dict) for k in
                ('routes','deliveries','pending','rides','active','device_epochs','requests')), 'ledger schema')
        return s

    def _txn(self, actor, action, request, payload, mutate):
        actor, request = token(actor), token(request)
        key = sha(canonical([actor,action,request]))
        digest = sha(canonical(payload))
        with self.lock:
            state = self._load()
            prior = state['requests'].get(key)
            if prior is not None:
                if prior['payload_sha256'] != digest:
                    raise Conflict('idempotency key reused with different payload')
                return copy.deepcopy(prior['result'])
            result = mutate(state)
            state['requests'][key] = {'payload_sha256':digest,'result':result}
            atomic_bytes(self.path,canonical(state))
            return copy.deepcopy(result)

    @staticmethod
    def _revision(s, route_id, rev):
        require(type(rev) is int and rev >= 1, 'revision')
        route = s['routes'].get(token(route_id))
        if route is None or str(rev) not in route['revisions']:
            raise Conflict('unknown revision')
        return route['revisions'][str(rev)]

    def _checked_blob(self, rec):
        digest = rec['blob_sha256']
        require(isinstance(digest,str) and HEX.fullmatch(digest) is not None, 'blob id')
        p = self.blobs/(digest+'.ntr')
        require(p.is_file() and not p.is_symlink(), 'missing or unsafe blob')
        data = p.read_bytes()
        require(sha(data) == digest, 'blob corruption')
        return data

    def read_blob(self, route_id, rev):
        with self.lock:
            return self._checked_blob(self._revision(self._load(),route_id,rev))

    def commit_revision(self, actor, request, blob, *, route_id, expected_head, source,
                        category, map_generation=None, active_generation=None, road_classes=None):
        """CAS on logical route head; new route expected_head=0. Not a preview API."""
        token(route_id)
        require(type(expected_head) is int and expected_head>=0,'expected head')
        require(source in SOURCES and category in CLASSES,'source/category')
        require(map_generation is None or isinstance(map_generation,str) and 0<len(map_generation)<=128,'map generation')
        require(active_generation is None or type(active_generation) is int and active_generation>=0,'active generation')
        # road_classes currently unknown or bounded nonnegative integer metres by class
        require(road_classes is None or isinstance(road_classes,dict) and len(road_classes)<=32 and
                all(isinstance(k,str) and 0<len(k)<=64 and type(v) is int and v>=0 for k,v in road_classes.items()),'road classes')
        info = inspect_ntr(blob)
        payload = {'route_id':route_id,'expected_head':expected_head,'source':source,'category':category,
                   'map_generation':map_generation,'active_generation':active_generation,'road_classes':road_classes,
                   'blob_sha256':info['blob_sha256']}
        def change(s):
            route = s['routes'].get(route_id,{'head':0,'revisions':{},'category':category,'archived':False})
            if route['head'] != expected_head: raise Conflict('stale head')
            if route['category'] == 'saved' and category != 'saved': raise Conflict('saved route downgrade')
            if route['archived']: raise Conflict('archived route')
            digest=info['blob_sha256']; p=self.blobs/(digest+'.ntr')
            if p.exists(): require(sha(p.read_bytes())==digest,'existing blob corruption')
            else: atomic_bytes(p,blob)
            rev=expected_head+1
            record=dict(info,route_id=route_id,revision=rev,source=source,map_generation=map_generation,
                        active_generation=active_generation,road_classes=road_classes,request_id=request,created_ns=time.time_ns())
            route['head']=rev; route['category']=category; route['revisions'][str(rev)]=record
            s['routes'][route_id]=route
            return record
        return self._txn(actor,'commit_revision',request,payload,change)

    def enqueue(self, actor, request, device, route_id, rev):
        token(device)
        def change(s):
            rec=self._revision(s,route_id,rev)
            self._checked_blob(rec)
            if s['routes'][route_id]['archived']: raise Conflict('archived route')
            old=s['pending'].get(device)
            if old:
                s['deliveries'][old]['state']='SUPERSEDED'
            did=uuid.uuid4().hex
            d={'delivery_id':did,'device':device,'route_id':route_id,'revision':rev,
               'blob_sha256':rec['blob_sha256'],'geometry_sha256':rec['geometry_sha256'],'state':'PENDING'}
            s['deliveries'][did]=d; s['pending'][device]=did
            return d
        return self._txn(actor,'enqueue',request,[device,route_id,rev],change)

    def acknowledge(self, device, request, delivery_id, route_id, rev, blob_sha256, geometry_sha256, state):
        """APPLIED assertion from authenticated client AFTER atomic installation.
        Server matches exact IDs/digests; client integration proves install ordering.
        """
        token(delivery_id)
        require(state in {'APPLIED','FAILED','CANCELLED'}, 'invalid client state')
        require(type(rev) is int and rev>=1 and isinstance(blob_sha256,str) and HEX.fullmatch(blob_sha256)
                and isinstance(geometry_sha256,str) and HEX.fullmatch(geometry_sha256),'ACK identity')
        def change(s):
            d=s['deliveries'].get(delivery_id)
            if not d or (d['device'],d['route_id'],d['revision'],d['blob_sha256'],d['geometry_sha256']) != (device,route_id,rev,blob_sha256,geometry_sha256):
                raise Conflict('delivery identity mismatch')
            if state == 'APPLIED': self._checked_blob(self._revision(s,route_id,rev))
            if d['state'] == state: return d
            if d['state'] in TERMINAL or s['pending'].get(device)!=delivery_id: raise Conflict('obsolete delivery')
            d['state']=state; s['pending'].pop(device,None)
            return d
        return self._txn(device,'ack',request,[delivery_id,route_id,rev,blob_sha256,geometry_sha256,state],change)

    def ride_event(self, device, request, session_id, session_generation, seq, kind, route_id, rev, blob_sha256):
        """Start/route_changed/end only, no GPS trace. Client durable outbox required.
        Per-device monotonic session events; closed sessions cannot be revived.
        """
        token(session_id)
        require(type(session_generation) is int and session_generation>=1,'session generation')
        require(type(seq) is int and seq>=1 and kind in {'start','route_changed','end'},'ride event')
        require(type(rev) is int and rev>=1 and isinstance(blob_sha256,str) and HEX.fullmatch(blob_sha256),'ride revision')
        sk=sha(canonical([device,session_id]))
        def change(s):
            r=self._revision(s,route_id,rev)
            self._checked_blob(r)
            if r['blob_sha256']!=blob_sha256: raise Conflict('ride digest mismatch')
            session=s['rides'].get(sk)
            if kind in {'start','route_changed'} and s['routes'][route_id]['archived']:
                raise Conflict('archived route')
            if kind=='start':
                if session is not None or seq!=1 or device in s['active'] or session_generation!=s['device_epochs'].get(device,0)+1:
                    raise Conflict('stale start or active session')
                session={'device':device,'session_id':session_id,'generation':session_generation,'closed':False,'events':[]}
                s['rides'][sk]=session; s['active'][device]=sk; s['device_epochs'][device]=session_generation
            elif not session or session['closed'] or session['generation']!=session_generation or s['active'].get(device)!=sk or seq!=len(session['events'])+1:
                raise Conflict('stale or out of order ride event')
            if kind=='end':
                prior=session['events'][-1]
                if (prior['route_id'],prior['revision'])!=(route_id,rev): raise Conflict('end revision mismatch')
                session['closed']=True; s['active'].pop(device,None)
            ev={'seq':seq,'kind':kind,'route_id':route_id,'revision':rev,'blob_sha256':blob_sha256}
            session['events'].append(ev)
            return ev
        return self._txn(device,'ride_event',request,[session_id,session_generation,seq,kind,route_id,rev,blob_sha256],change)

    def set_archived(self, actor, request, route_id, expected_head, archived):
        require(type(expected_head) is int and expected_head>=1 and type(archived) is bool,'archive arguments')
        def change(s):
            route=s['routes'].get(token(route_id))
            if not route or route['head']!=expected_head: raise Conflict('stale head')
            if archived:
                if any(d['route_id']==route_id and d['state']=='PENDING' for d in s['deliveries'].values()):
                    raise Conflict('pending delivery')
                if any(not r['closed'] and r['events'][-1]['route_id']==route_id for r in s['rides'].values()):
                    raise Conflict('active ride')
            route['archived']=archived
            return {'route_id':route_id,'head':expected_head,'archived':archived}
        return self._txn(actor,'archive',request,[route_id,expected_head,archived],change)

    def usage(self):
        """Read-only aggregate reference report; never permission to delete."""
        with self.lock:
            s=self._load(); counts={k:0 for k in CLASSES}; refs={}
            def add(rid,rev,kind):
                key=(rid,rev); refs.setdefault(key,set()).add(kind)
            for rid,r in s['routes'].items():
                counts[r['category']]+=1
                for rev in r['revisions']:
                    add(rid,int(rev),r['category'])
                    if r['archived']: add(rid,int(rev),'archived')
            for d in s['deliveries'].values():
                add(d['route_id'],d['revision'],'pending' if d['state']=='PENDING' else 'delivery_history')
            for ride in s['rides'].values():
                for e in ride['events']: add(e['route_id'],e['revision'],'ride_history')
                if not ride['closed']:
                    e=ride['events'][-1];add(e['route_id'],e['revision'],'active_ride')
            refcounts={}
            for labels in refs.values():
                for label in labels:refcounts[label]=refcounts.get(label,0)+1
            referenced={r['blob_sha256'] for x in s['routes'].values() for r in x['revisions'].values()}
            files={p.stem for p in self.blobs.glob('*.ntr')}
            return {'routes_by_category':counts,'revisions':sum(len(r['revisions']) for r in s['routes'].values()),
                    'references_by_kind':refcounts,'pending':len(s['pending']),'active_rides':len(s['active']),
                    'orphan_blobs':len(files-referenced),'missing_blobs':len(referenced-files),'deletion_allowed':False}
