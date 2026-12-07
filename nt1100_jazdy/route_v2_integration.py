"""Dormant integration of P1 wire into the existing HA add-on. No new listener.
Activation is explicit; the proxy must authenticate its own hop and strip client proof.
The legacy index remains untouched by v2. Immutable legacy snapshots are made on demand.
"""
from __future__ import annotations
import hmac
import ipaddress
import json
import re
import secrets
import ssl
import socket
import stat
from pathlib import Path
from route_integrity import inspect_ntr, sha, canonical, HEX, MAX_BLOB, Invalid, Conflict
from route_v2 import WireService, WireError, need, uid, integer, new_id, CAPABILITIES, PREFIX, strict_json
from route_v2_http import try_handle
from route_v2_features import Features
from route_saved import attach, SavedRoutes

DEV = re.compile(r'[A-Za-z0-9_-]{4,40}\Z')
OWNER = '/api/nav/p1/'


def config(data):
    p = Path(data)/'apex-route-v2.json'
    if not p.exists(): return {'enabled':False}
    st = p.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_mode & 0o077 or st.st_size > 8192:
        raise ValueError('unsafe P1 config file')
    j = json.loads(p.read_bytes())
    allowed = {'enabled','proxy_ip','proxy_proof_sha256','owner_secret_sha256','r5_enabled','r5_traffic_enabled','saved_routes_enabled','legacy_ride_session_enabled'}
    if not isinstance(j,dict) or not set(j)<=allowed or type(j.get('enabled')) is not bool:
        raise ValueError('invalid P1 config')
    for k in ('r5_enabled','r5_traffic_enabled','saved_routes_enabled','legacy_ride_session_enabled'):
        if k in j and type(j[k]) is not bool:raise ValueError('invalid P1 feature flag')
    if j.get('saved_routes_enabled') and not j['enabled']:raise ValueError('saved routes require enabled')
    if j.get('r5_traffic_enabled') and not j.get('r5_enabled'):raise ValueError('R5 traffic requires R5')
    for k in ('proxy_proof_sha256','owner_secret_sha256'):
        if k in j and (not isinstance(j[k],str) or not HEX.fullmatch(j[k])): raise ValueError('invalid P1 digest')
    if ('proxy_ip' in j)!=('proxy_proof_sha256' in j): raise ValueError('incomplete proxy trust')
    if 'proxy_ip' in j:
        ip=ipaddress.ip_address(j['proxy_ip'])
        if ip.is_unspecified or ip.is_multicast: raise ValueError('invalid proxy peer')
        j['proxy_ip']=str(ip)
    return j


def single(headers,name):
    vals=headers.get_all(name) or []
    return vals[0] if len(vals)==1 else None


def matches(raw, digest):
    return bool(isinstance(raw,str) and re.fullmatch(r'[A-Za-z0-9_-]{43}',raw) and isinstance(digest,str)
                and hmac.compare_digest(sha(raw.encode('ascii')),digest))


def secure_transport(h, cfg):
    if isinstance(h.connection, ssl.SSLSocket): return True
    try: peer=str(ipaddress.ip_address(h.client_address[0]))
    except (ValueError,TypeError): return False
    return bool(cfg.get('proxy_ip')==peer and single(h.headers,'X-Forwarded-Proto')=='https'
                and matches(single(h.headers,'X-Apex-Proxy-Proof'),cfg.get('proxy_proof_sha256')))


def protected_legacy(nav, rid):
    """Conservative guard for existing AUTOMATIC cleanup only; no migration/deletion."""
    with nav.lock:
        idx=nav.index(); s=nav.state
        row=next((x for x in idx['routes'] if x['id']==rid),None)
        if not row or row.get('zapisana') is not False or row.get('library_user_saved') is True or idx.get('current')==rid:return True
        if any(isinstance(x,dict) and x.get('rid')==rid for x in s.get('current_history',[])):return True
        if any(isinstance(x,dict) and x.get('rid')==rid for x in (s.get('jazdy') or {}).values()):return True
        if any(isinstance(x,dict) and x.get('rid')==rid and x.get('stan')=='czeka' for x in (s.get('przesylki') or {}).values()):return True
        return False


class Integration:
    def __init__(self, nav, data, pack_ntr, log=lambda *a:None, *, track_root=None):
        self.nav,self.pack_ntr=nav,pack_ntr
        self.service=None;self.cfg={'enabled':False};self.fault=False
        root=Path(data)/'apex-route-v2'
        try:
            self.cfg=config(data)
            if self.cfg['enabled'] or root.exists():
                self.service=WireService(root, initialize_identity=self.cfg['enabled'])
                attach(self.service, self.cfg['enabled'] and self.cfg.get('saved_routes_enabled',False))
            if self.cfg['enabled'] and self.cfg.get('r5_enabled'):
                self.service.features=Features(self.service,nav,pack_ntr,track_root,traffic_enabled=self.cfg.get('r5_traffic_enabled',False))
        except (OSError,ValueError,RuntimeError,TypeError,AttributeError):
            self.fault=True;log('APEX P1: v2 unavailable; inspect configuration/ledger offline')
    @property
    def enabled(self):return bool(self.service and self.cfg.get('enabled') and not self.fault)
    def close(self):
        if self.service:self.service.close()
    def _bindings(self,s):return s.setdefault('legacy_bindings',{})
    def bound(self, legacy):
        if not legacy:return None
        if self.fault:raise WireError(503,'v2_unavailable')
        if not self.service:return None
        with self.service.ledger.lock:return self._bindings(self.service._load()).get(legacy)
    def legacy_device(self, dev):
        with self.service.ledger.lock:
            return next((k for k,v in self._bindings(self.service._load()).items() if v==dev),None)
    def issue(self, legacy, rotate=False):
        need(self.enabled,'v2_unavailable',503);need(isinstance(legacy,str) and DEV.fullmatch(legacy));need(type(rotate) is bool)
        # Never strand a pending legacy parcel or an existing active legacy ride during enrolment.
        with self.nav.lock:
            need(legacy in (self.nav.state.get('urzadzenia') or {}),'unknown_legacy_device',404)
            if not rotate:
                need((self.nav.state.get('przesylki') or {}).get(legacy,{}).get('stan')!='czeka','legacy_delivery_pending',409)
                need(legacy not in (self.nav.state.get('jazdy') or {}),'legacy_ride_present',409)
            with self.service.ledger.lock:
                s=self.service._load(); bindings=self._bindings(s); dev=bindings.get(legacy)
                need(bool(dev)==rotate,'device_exists_or_missing',409)
                dev=dev or new_id(); token=secrets.token_urlsafe(32)
                s['wire_devices'][dev]=dict(s['wire_devices'].get(dev) or {},enabled=True,token_sha256=sha(token.encode('ascii')))
                bindings[legacy]=dev;self.service._save(s)
                return {'ok':True,'device_id':dev,'token':token}
    def _snapshot(self,rid):
        integer(rid,1)
        with self.nav.lock:
            row=next((x for x in self.nav.index()['routes'] if x['id']==rid),None)
            route=self.nav.route(rid)
            need(bool(row and route),'legacy_route_not_found',404)
            p=Path(self.nav.route_path(rid,'ntr'))
            need(p.is_file() and not p.is_symlink() and p.stat().st_size<=MAX_BLOB,'legacy_blob_unavailable',409)
            blob=p.read_bytes();info=inspect_ntr(blob)
            need(route.get('id')==rid==info['legacy_id'] and route.get('version')==row.get('version')==info['legacy_version'],'legacy_revision_mismatch',409)
            need(self.pack_ntr(route)==blob,'legacy_pair_mismatch',409)
            need(bool(route.get('zapisana'))==bool(row.get('zapisana')),'legacy_pair_mismatch',409)
            # R8.2.1: classification uses effective_saved (an explicit keep counts); the pair check above still uses the ORIGINAL flag.
            return blob,info,'saved' if (row.get('zapisana') is True or row.get('library_user_saved') is True) else 'review'
    def capture(self,rid, legacy_device=None, request_id=None):
        """Snapshot + optional enqueue committed together in the v2 ledger.
        Legacy save precedes this operation, so callers must report partial legacy success.
        No legacy file or current mutation here. Never recompute route geometry.
        """
        need(self.enabled,'v2_unavailable',503)
        blob,info,category=self._snapshot(rid);req=request_id or new_id();uid(req)
        w=self.service
        with w.ledger.lock:
            s=w._load(); dev=self._bindings(s).get(legacy_device) if legacy_device else None
            if legacy_device:need(dev and s['wire_devices'].get(dev,{}).get('enabled'),'unknown_device',409)
            def change():
                links=s.setdefault('legacy_links',{}); prev=links.get(str(rid)); route_id=prev['route_id'] if prev else new_id()
                if prev:
                    need(not s['routes'][route_id]['archived'],'archived_route',409)
                    need(info['legacy_version']>=prev['legacy_version'],'legacy_revision_rollback',409)
                    if info['legacy_version']==prev['legacy_version']:
                        need(info['blob_sha256']==prev['blob_sha256'],'legacy_revision_collision',409)
                if prev and prev['blob_sha256']==info['blob_sha256']:
                    rec=w._record(s,route_id,prev['revision']);w.ledger._checked_blob(rec)
                else:
                    rec=w._revision_new(s,blob,info,'ha',category,route_id,prev['revision'] if prev else 0,req)
                    links[str(rid)]={'route_id':route_id,'revision':rec['revision'],'legacy_version':info['legacy_version'],'blob_sha256':info['blob_sha256']}
                if category=='saved':s['routes'][route_id]['category']='saved'
                result={'ok':True,'route_id':route_id,'revision':rec['revision'],'blob_sha256':rec['blob_sha256']}
                if dev:
                    old=s['pending'].get(dev)
                    if old:s['deliveries'][old]['state']='SUPERSEDED'
                    did=new_id();d={'delivery_id':did,'device':dev,'route_id':route_id,'revision':rec['revision'],'blob_sha256':rec['blob_sha256'],'geometry_sha256':rec['geometry_sha256'],'state':'PENDING'}
                    s['deliveries'][did]=d;s['pending'][dev]=did;result['delivery']=w._public_delivery(d)
                return result
            return w._txn(s,'owner','legacy_capture',req,sha(canonical([rid,info['blob_sha256'],dev,category])),change)
    def _exact_link(self,row,link):
        """Dedup proof: SAME legacy version and SAME blob SHA, checked on the NTR file AND the JSON/index. No name/km."""
        try:
            p=Path(self.nav.route_path(row['id'],'ntr'))
            if not (p.is_file() and not p.is_symlink() and p.stat().st_size<=MAX_BLOB):return False
            blob=p.read_bytes();info=inspect_ntr(blob);route=self.nav.route(row['id'])
            return bool(route and info['legacy_id']==row['id'] and info['legacy_version']==row.get('version')==link['legacy_version']==route.get('version')
                        and info['blob_sha256']==link['blob_sha256'] and self.pack_ntr(route)==blob)
        except (OSError,Invalid,KeyError,TypeError,ValueError):return False
    BLOB_SAVED='api/nav/p1/saved-route/%s/blob'
    BLOB_ROUTE='api/nav/p1/route/%s/%d/blob'
    def _devices(self,s):
        """Active, normal-profile v2 devices only. No tokens, no hashes; label from the bound legacy device if known."""
        names=(self.nav.state.get('urzadzenia') or {});bound={v:k for k,v in self._bindings(s).items()}
        out=[]
        for d,r in sorted(s['wire_devices'].items()):
            if not r.get('enabled') or r.get('profile')=='test':continue
            lg=bound.get(d);nm=(names.get(lg) or {}).get('name') if lg else None
            out.append({'device_id':d,'name':nm if isinstance(nm,str) and nm else None})
        return out
    def library(self):
        """Owner projection schema 2. `rows` is the ONLY canonical list of the shared library: row_kind legacy | v2_owner | v2_saved,
        keys legacy:<id> / v2-owner:<route_id> / v2-saved:<saved_id>, each with `section`, `in_use`, `can`. Old fields (sections, legacy,
        saved_routes ...) are kept for /p1-library and administration only. Legacy rows come from ONE projection (Nav.library_routes()).
        Lock order nav.lock -> ledger.lock; no nav callbacks under ledger.lock; read-only; test profile hidden."""
        need(self.enabled,'v2_unavailable',503)
        with self.nav.lock:
            proj=self.nav.library_routes();idx=self.nav.index();current=idx.get('current')
            legacy=[r for k in ('saved','in_use','review','technical','archive') for r in proj['sections'].get(k,[])]
            with self.service.ledger.lock:
                s=self.service._load();links=s.get('legacy_links',{});v=self.service.owner_library()
                devices=self._devices(s);can_target=bool(devices)
                for k in ('saved','review','technical','archive','in_use'):
                    for x in v['sections'][k]:
                        x['legacy_id']=next((int(i) for i,l in links.items() if l['route_id']==x['route_id']),None)
                linked={int(i):l for i,l in links.items()}
                by_id={x['id']:x for x in legacy}
                exact={i for i,x in by_id.items() if i in linked and self._exact_link(x,linked[i])}
                rows=[];hidden=[]
                cat={r['id']:k for k in proj['sections'] for r in proj['sections'][k]}
                for x in legacy:
                    rid=x['id'];ref=bool(x.get('referenced'));l=linked.get(rid);arch=x.get('library_archived') is True
                    section=cat[rid]
                    rows.append({'key':'legacy:%d'%rid,'row_kind':'legacy','id':rid,'name':x.get('name'),'version':x.get('version'),
                                 'library_meta_version':x.get('library_meta_version') or 0,'km':x.get('km'),'min':x.get('min'),'variant':x.get('variant'),
                                 'created':x.get('created'),'section':section,'archived':arch,'in_use':ref,'referenced':ref,
                                 'stale_ride':x.get('stale_ride') is True,'effective_saved':bool(x.get('effective_saved')),
                                 'zapisana':x.get('zapisana') is True,'library_user_saved':x.get('library_user_saved') is True,
                                 'inventory_pending':x.get('inventory_pending') is True,'current':rid==current,'refs':x.get('refs'),
                                 'linked_route_id':l['route_id'] if l else None,'linked_revision':l['revision'] if l else None,
                                 'link_state':None if not l else ('exact' if rid in exact else 'mismatch'),
                                 'can':{'show':True,'send':True,'gpx':True,'keep':not x.get('effective_saved') and not arch,
                                        'archive':not arch and not ref,'restore':arch}})
                v['legacy']=[{'id':r['id'],'name':r['name'],'version':r['version'],'category':'saved' if r['zapisana'] else 'review','in_use':r['in_use'],
                              'linked_revision':linked.get(r['id']),'linked_version_matches':bool(linked.get(r['id']) and linked[r['id']]['legacy_version']==r['version'])}
                             for r in rows]
                pairs={(r['route_id'],r['revision']) for r in v['sections']['in_use']}
                saved=self.service.saved.rows(s) if self.service.saved is not None else []
                aliased={(x['route_id'],x['revision']):x['saved_id'] for x in saved}
                for k in ('saved','review','technical','archive'):
                    for x in v['sections'][k]:
                        lid=x['legacy_id'];l=linked.get(lid) if lid is not None else None
                        if (x['route_id'],x['revision']) in aliased and lid is None:     # the explicit v2_saved row below IS this artifact revision
                            hidden.append({'route_id':x['route_id'],'saved_id':aliased[(x['route_id'],x['revision'])],'key':'v2-owner:'+x['route_id'],'reason':'saved_alias'});continue
                        # dedup ONLY for the exact captured revision: same legacy version/pair/link/SHA AND this very v2 revision
                        if l and lid in exact and x['revision']==l['revision'] and x['blob_sha256']==l['blob_sha256']:
                            hidden.append({'route_id':x['route_id'],'legacy_id':lid,'key':'v2-owner:'+x['route_id']});continue
                        conflict=lid is not None;ref=(x['route_id'],x['revision']) in pairs
                        section='archive' if x['archived'] else ('review' if conflict else ('in_use' if ref and x['category']!='saved' else x['category']))
                        rows.append({'key':'v2-owner:'+x['route_id'],'row_kind':'v2_owner','route_id':x['route_id'],'revision':x['revision'],'name':x['name'],
                                     'distance_m':x['distance_m'],'blob_sha256':x['blob_sha256'],'geometry_sha256':x['geometry_sha256'],
                                     'section':section,'archived':x['archived'],'in_use':ref,'legacy_id':lid,'link_state':'different_revision' if conflict else None,
                                     'blob_url':self.BLOB_ROUTE%(x['route_id'],x['revision']),
                                     'can':{'show':True,'send':can_target and not x['archived'],'archive':not x['archived'] and not ref,'restore':x['archived']}})
                for x in saved:
                    arch=x['archived']
                    rows.append(dict(x,key='v2-saved:'+x['saved_id'],row_kind='v2_saved',section='archive' if arch else 'saved',
                                     blob_url=self.BLOB_SAVED%x['saved_id'],
                                     can={'show':True,'send':can_target and not arch,'archive':not arch and not x['in_use'],'restore':arch}))
                v['saved_routes']=saved
                counts={}
                for r in rows:counts[r['section']]=counts.get(r['section'],0)+1
                history=[dict(h) for h in proj.get('ride_history',[])];seen={h.get('session_id') for h in history}
                for x in v['sections']['ride_history']:
                    sid=x.get('session_id')
                    if sid in seen:continue
                    seen.add(sid);ev=x.get('events') or []
                    history.append({'key':'v2-ride:%s'%sid,'row_kind':'v2_ride','session_id':sid,'status':'closed' if x.get('closed') else 'active',
                                    'events':len(ev),'started':(ev[0].get('client_ts_ms') if ev else None)})
                v.update(schema=2,ok=True,rows=rows,history=history,devices=devices,counts=counts,hidden_duplicates=hidden,partial=False,
                         projection_status='complete',saved_routes_status={'enabled':bool(self.service.saved_enabled)},test_profile_hidden=True,
                         refs_unknown=proj.get('refs_unknown',[]))
                v['legacy_included']=True;v['legacy_history_verified']=False
                if self.service.features is not None:
                    v['track_links']=[{**x,'source_integrity':'requires_track_read'} for x in s.get('track_links',{}).values()]
                return v
    @property
    def disabled_healthy(self):
        """R8.2.1: v2 is DELIBERATELY off (valid config with enabled=false) while the ledger is open and healthy.
        A fault, a missing ledger or an invalid configuration is NOT this state (those keep 503)."""
        return bool(self.service is not None and not self.fault and self.cfg.get('enabled') is False
                    and not self.service._lease.closed)
    def _disabled_ping(self,h,q,secure,legacy_admin,legacy_readonly):
        """GET /api/nav/ping with a Bearer while enabled=false. READ-ONLY: no ledger write, no note_screen, no dev_seen,
        no parcel, no token/capability. Fail closed on every doubt; never retried without the Bearer by the server.
        valid bearer + normal profile + bound legacy device + valid legacy ADMIN credential -> legacy panel read, explicit
        v2_status 'disabled', capabilities []. Any other VALID bearer (test/unbound/no legacy credential) -> minimal status."""
        def deny(status,code):
            h.close_connection=True;h.send(status,{'ok':False,'code':code});return True
        try:
            if not secure:return deny(403,'https_required')
            if h.headers.get('Transfer-Encoding') or len(h.headers.get_all('Content-Length') or [])>1 or single(h.headers,'Content-Length') not in (None,'0'):
                return deny(400,'bad_framing')
            if len(h.headers.get_all('Authorization') or [])!=1:return deny(401,'unauthorized')
            if len(h.headers.get_all('X-Klucz') or [])>1 or (h.headers.get('X-Klucz') and q.get('klucz')):return deny(400,'bad_request')
            with self.service.ledger.lock:
                s=self.service._load();dev=self.service._auth(s,h.headers.get('Authorization'),secure)
                normal=self.service.profile(s,dev)=='normal'
                legacy=next((k for k,v in self._bindings(s).items() if v==dev),None)
        except WireError as e:return deny(e.status,e.code)
        except (Invalid,Conflict,OSError,ValueError,TypeError,KeyError,AttributeError):return deny(503,'ledger_unavailable')
        supplied=bool(h.headers.get('X-Klucz') or q.get('klucz'))
        admin=bool(legacy_admin and legacy_admin(h,q))
        if supplied and not admin:return deny(403,'legacy_credential_invalid')
        if normal and legacy and admin and legacy_readonly:
            return legacy_readonly(h,'/api/nav/ping',q)
        h.send(200,{'ok':True,'api':2,'v2_status':'disabled','capabilities':[]});return True
    def device_http(self,h,method,path,q,legacy_ping=None,legacy_admin=None,legacy_readonly=None):
        bearer_ping=path=='/api/nav/ping' and bool(h.headers.get('Authorization'))
        if not (path.startswith(PREFIX) or bearer_ping):return False
        secure=secure_transport(h,self.cfg)
        if bearer_ping and method=='GET' and self.disabled_healthy:
            return self._disabled_ping(h,q,secure,legacy_admin,legacy_readonly)
        # Preserve panel fields ONLY when both credentials are valid. No bearer access to legacy private data.
        if bearer_ping and method=='GET' and self.enabled and secure and legacy_ping and legacy_admin and legacy_admin(h,q):
            try:
                need(not h.headers.get('Transfer-Encoding') and single(h.headers,'Content-Length') in (None,'0') and len(h.headers.get_all('Content-Length') or [])<=1,'bad_framing')
                dev=self.service.authenticate(single(h.headers,'Authorization'),secure); legacy=self.legacy_device(dev)
                if legacy:
                    clean=dict(q,dev=legacy);clean.pop('dn',None)
                    return legacy_ping(h,path,clean,p1_device=dev)
            except WireError as e:
                h.close_connection=True;h.send(e.status,{'ok':False,'code':e.code});return True
            except (Invalid,Conflict,OSError,ValueError,TypeError,KeyError,AttributeError):
                h.close_connection=True;h.send(503,{'ok':False,'code':'ledger_unavailable'});return True
        return try_handle(h,method,path,self.service,secure=secure,enabled=self.enabled)
    def owner_request(self,h,method,path):
        if not path.startswith(OWNER):return False
        def fail(status,code):
            h.close_connection=True;h.send(status,{'ok':False,'code':code});return True
        if not self.enabled:return fail(503,'v2_unavailable')
        if not matches(single(h.headers,'X-Apex-Owner'),self.cfg.get('owner_secret_sha256')):return fail(403,'owner_required')
        if h.headers.get('Transfer-Encoding') or len(h.headers.get_all('Content-Length') or [])>1:return fail(400,'bad_framing')
        raw=b'';length=h.headers.get('Content-Length')
        if method=='POST':
            if (single(h.headers,'Content-Type') or '').split(';')[0].strip().lower()!='application/json':return fail(415,'bad_content_type')
            if length is None:return fail(411,'length_required')
            if not length.isascii() or not length.isdecimal() or len(length)>7:return fail(400,'bad_framing')
            n=int(length)
            if n>65536:return fail(413,'body_too_large')
            old=h.connection.gettimeout()
            try:
                h.connection.settimeout(30);raw=h.rfile.read(n)
                if len(raw)!=n:return fail(400,'truncated_body')
            except (OSError,socket.timeout):return fail(408,'read_timeout')
            finally:h.connection.settimeout(old)
        elif length not in (None,'0'):return fail(400,'bad_framing')
        return self.owner_http(h,method,path,raw)
    def owner_http(self,h,method,path,raw=b''):
        # Call ONLY from Page after its existing HA ingress peer check. Extra independent owner secret required.
        if not path.startswith(OWNER):return False
        try:
            need(self.enabled,'v2_unavailable',503)
            need(matches(single(h.headers,'X-Apex-Owner'),self.cfg.get('owner_secret_sha256')),'owner_required',403)
            if method=='GET' and path==OWNER+'library':out=self.library()
            elif method=='POST' and path==OWNER+'device/issue':
                j=strict_json(raw,('legacy_device',),('rotate',));out=self.issue(j['legacy_device'],j.get('rotate',False))
            elif method=='POST' and path==OWNER+'device/revoke':
                j=strict_json(raw,('device_id',));self.service.owner_revoke(j['device_id']);out={'ok':True}
            elif method=='POST' and path==OWNER+'device/issue-test':out=self.service.saved.issue_test(raw)
            elif method=='POST' and path==OWNER+'device/rotate-test':out=self.service.saved.rotate_test(raw)
            elif method=='POST' and path==OWNER+'device/save-grant':out=self.service.saved.save_grant(raw)
            elif method=='GET' and path==OWNER+'library/test':out=self.service.saved.test_library()
            elif path.startswith(OWNER+'saved-route/'):
                parts=path[len(OWNER+'saved-route/'):].split('/')
                if len(parts)==2 and method=='GET' and parts[1]=='blob':
                    status,data,extra=self.service.saved.owner_blob(parts[0]);extra=dict(extra);h.send(status,data,extra.pop('Content-Type'),extra);return True
                if len(parts)==2 and method=='POST' and parts[1] in ('update','archive','deliver'):
                    out=getattr(self.service.saved,'owner_'+parts[1])(parts[0],raw)
                else:raise WireError(404,'not_found')
            elif path.startswith(OWNER+'route/'):
                parts=path[len(OWNER+'route/'):].split('/')
                if len(parts)==3 and parts[1].isascii() and parts[1].isdecimal() and len(parts[1])<=9:
                    if method=='GET' and parts[2]=='blob':
                        status,data,extra=self.service.owner_revision_blob(parts[0],int(parts[1]));extra=dict(extra);h.send(status,data,extra.pop('Content-Type'),extra);return True
                    if method=='POST' and parts[2]=='deliver':out=self.service.owner_revision_deliver(parts[0],int(parts[1]),raw)
                    else:raise WireError(404,'not_found')
                else:raise WireError(404,'not_found')
            elif method=='POST' and path==OWNER+'archive':
                j=strict_json(raw,('request_id','route_id','expected_head','archived'));out=self.service.owner_archive(j['request_id'],j['route_id'],j['expected_head'],j['archived'])
            elif method=='POST' and path==OWNER+'capture':
                j=strict_json(raw,('request_id','legacy_id'),('legacy_device',));out=self.capture(j['legacy_id'],j.get('legacy_device'),j['request_id'])
            elif method=='POST' and path in (OWNER+'track/link',OWNER+'track/report'):
                features=self.service.features;need(features is not None,'feature_unavailable',503)
                if path.endswith('/link'):
                    j=strict_json(raw,('request_id','device_id','session_id','ride_number','clock_offset_ms'));out=features.link(j)
                else:
                    j=strict_json(raw,('device_id','session_id'));out=features.linked(j)
            else:raise WireError(404,'not_found')
            h.send(200,out)
        except WireError as e:h.send(e.status,{'ok':False,'code':e.code,**e.extra})
        except (Invalid,Conflict,OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError):h.send(503,{'ok':False,'code':'ledger_unavailable'})
        return True
