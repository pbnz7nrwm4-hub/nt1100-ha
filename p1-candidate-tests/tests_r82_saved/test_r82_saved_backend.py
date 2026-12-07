"""R8.2 HA-A acceptance: S01-S09, S12-S13 (server part), U01-U03 (server part), O01-O02.
Real Integration + WireService + real HTTP listener; trusted-proxy proof like production. All fixtures synthetic."""
import copy, http.client, http.server, json, os, secrets, struct, sys, tempfile, threading, unittest, uuid
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT.parent/'nt1100_jazdy'))
import route_v2
from route_integrity import inspect_ntr, sha, canonical
from route_v2_integration import Integration, config
from route_saved import intent_request_id
A=(ROOT/'fixtures/trasa.ntr').read_bytes();B=(ROOT/'fixtures/demo.ntr').read_bytes()
PREFIX='/api/nav/v2/';OWN='/api/nav/p1/'
def u():return str(uuid.uuid4())
def dump(j):return json.dumps(j,separators=(',',':')).encode()

class FakeNav:
    def __init__(self,root):
        self.root=Path(root);self.lock=threading.RLock();self.state={'urzadzenia':{'tabletA':{},'tabletB':{},'legacy1':{}}};self.idx={'routes':[],'current':None};self.rows={}
    def index(self):return copy.deepcopy(self.idx)
    def route(self,rid):return copy.deepcopy(self.rows.get(rid))
    def route_path(self,rid,ext):return str(self.root/f'{rid}.{ext}')
    def library_routes(self):
        # R8.2.1: minimal faithful stand-in of Nav.library_routes() (one projection: sections + effective_saved/referenced)
        sec={k:[] for k in ('saved','in_use','review','technical','archive')};idx=self.index()
        for r in sorted(idx['routes'],key=lambda r:-r['id']):
            es=r.get('zapisana') is True or r.get('library_user_saved') is True;ref=idx.get('current')==r['id']
            x=dict(r,referenced=ref,effective_saved=es,library_meta_version=r.get('library_meta_version') or 0,refs={'active':['current'] if ref else [],'durable':[]})
            sec['archive' if r.get('library_archived') is True and not ref else 'saved' if es and r.get('library_archived') is not True else 'in_use' if ref else 'technical' if r.get('library_technical') is True and r.get('zapisana') is False else 'review'].append(x)
        return {'schema':1,'sections':sec,'deletion_allowed':False,'ride_history':[],'refs_unknown':[]}
    def save(self,rid,version,blob=A,saved=True,name='Synthetic route'):
        b=bytearray(blob);struct.pack_into('<II',b,8,rid,version);b=bytes(b)
        Path(self.route_path(rid,'ntr')).write_bytes(b);self.rows[rid]={'id':rid,'version':version,'zapisana':saved,'blob':b}
        self.idx['routes']=[x for x in self.idx['routes'] if x['id']!=rid]+[{'id':rid,'version':version,'zapisana':saved,'name':name}]
        return b

def settings(root,**kw):
    p=Path(root)/'apex-route-v2.json';p.write_bytes(canonical(dict(enabled=True,**kw)));p.chmod(0o600)

class Base(unittest.TestCase):
    saved_flag=True;dual=False
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.n=FakeNav(self.root)
        self.secret=secrets.token_urlsafe(32);self.proof=secrets.token_urlsafe(32)
        self.start()
        self.srv=http.server.ThreadingHTTPServer(('127.0.0.1',0),self.handler());self.port=self.srv.server_port
        self.th=threading.Thread(target=self.srv.serve_forever,daemon=True);self.th.start()
        self.a=self.i.issue('tabletA');self.b=self.i.issue('tabletB')
        self.tick=1760000000000;self.i.service.clock_ms=self.clock
        if self.saved_flag:
            for d in (self.a,self.b):self.grant(d)
    def clock(self):
        self.tick+=1;return self.tick
    def start(self):
        settings(self.root,owner_secret_sha256=sha(self.secret.encode()),proxy_ip='127.0.0.1',proxy_proof_sha256=sha(self.proof.encode()),saved_routes_enabled=self.saved_flag,r5_enabled=True)
        self.i=Integration(self.n,self.root,lambda x:x['blob'])
    def handler(self):
        P=self
        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def send(self,status,body,ctype='application/json',extra=None):
                b=body if isinstance(body,bytes) else dump(body);self.send_response(status);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(b)))
                for k,v in (extra or {}).items():self.send_header(k,v)
                self.end_headers();self.wfile.write(b)
            def go(self):
                path=self.path.split('?')[0]
                if P.i.owner_request(self,self.command,path):return
                q={}
                if not P.i.device_http(self,self.command,path,q,legacy_ping=P.legacy_ping,legacy_admin=lambda a,b:P.dual):self.send(200,{'legacy':True})
            do_GET=do_POST=do_PUT=go
        return H
    def legacy_ping(self,h,path,q,p1_device=None):
        self.legacy_called=True;h.send(200,{'legacy_ping':True});return True
    def tearDown(self):
        self.srv.shutdown();self.srv.server_close();self.th.join();self.i.close();self.tmp.cleanup()
    # ---- HTTP helpers
    def req(self,method,path,body=None,token=None,headers=(),proof=True,owner=False,dup=()):
        c=http.client.HTTPConnection('127.0.0.1',self.port,timeout=10)
        c.putrequest(method,path,skip_accept_encoding=True)
        hs=[]
        if token:hs.append(('Authorization','Bearer '+token))
        if proof:hs+= [('X-Forwarded-Proto','https'),('X-Apex-Proxy-Proof',self.proof)]
        if owner:hs.append(('X-Apex-Owner',self.secret))
        hs+=list(headers)+list(dup)
        if body is not None:
            body=body if isinstance(body,bytes) else dump(body)
            if not any(k.lower()=='content-type' for k,_ in hs):hs.append(('Content-Type','application/json'))
            hs.append(('Content-Length',str(len(body))))
        for k,v in hs:c.putheader(k,v)
        c.endheaders(body)
        r=c.getresponse();data=r.read();h=dict(r.getheaders());c.close()
        try:j=json.loads(data)
        except ValueError:j=data
        return r.status,j,h
    def own(self,method,path,body=None):return self.req(method,OWN+path,body,owner=True,proof=False)
    def grant(self,dev,enabled=True):
        st,j,_=self.own('POST','device/save-grant',dict(request_id=u(),device_id=dev['device_id'],enabled=enabled));self.assertEqual(st,200,j);return j
    def led(self):return self.i.service.ledger.path.read_bytes()
    def ledger(self):return json.loads(self.led())
    def register(self,tok,blob=A):
        i=inspect_ntr(blob);h=[('Content-Type','application/octet-stream'),('X-Request-Id',u()),('X-Result-Id',u()),('X-Route-Source','local'),('X-Geometry-Sha256',i['geometry_sha256']),('X-Axis-Sha256',i['axis_sha256'])]
        st,j,_=self.req('PUT',PREFIX+'route/'+i['blob_sha256'],blob,tok,h);self.assertEqual(st,200,j);return j
    def sv(self,blob=A,intent=None,**over):
        intent=intent or u();i=inspect_ntr(blob)
        b=dict(intent_id=intent,request_id=intent_request_id(intent),created_at_ms=1760000000000,name='Beskidy',blob_sha256=i['blob_sha256'],geometry_sha256=i['geometry_sha256'],result_id=None,route_id=None,revision=None,ride_session_id=None);b.update(over)
        return intent,b
    def put(self,tok,intent,body,raw=None,headers=None,dup=()):
        raw=raw if raw is not None else dump(body)
        h=[('X-Request-Id',body['request_id'] if isinstance(body,dict) and 'request_id' in body else u())] if headers is None else headers
        return self.req('PUT',PREFIX+'saved-route/'+intent,raw,tok,h,dup=dup)
    def create(self,tok,blob=A,**over):
        intent,b=self.sv(blob,**over);st,j,_=self.put(tok,intent,b);return st,j,intent,b
    def mk(self,dev=None,blob=A,**over):
        dev=dev or self.a;self.register(dev['token'],blob);st,j,intent,b=self.create(dev['token'],blob,**over);self.assertEqual(st,201,j);return j,intent,b

class SavedCore(Base):
    def test_vector_request_id(self):
        intent='11111111-2222-4333-8444-555555555555'   # contract-vector.json (synthetic)
        self.assertEqual(intent_request_id(intent),'d3fafd23-116a-3bc9-acdf-45a7627d6ecb')
        # placeholder hashes: 422 blob_unknown until authorized exact registration (vector 'first')
        st,j,_=self.put(self.a['token'],intent,self.sv(intent=intent,blob_sha256='a'*64,geometry_sha256='b'*64)[1])
        self.assertEqual((st,j['code']),(422,'blob_unknown'))
    def test_S01_save_without_ride_no_other_mutation(self):
        self.register(self.a['token']);before=self.ledger();blobs=sorted(p.name for p in self.i.service.ledger.blobs.iterdir())
        nav=copy.deepcopy((self.n.idx,self.n.state,self.n.rows))
        st,j,intent,b=self.create(self.a['token'])
        self.assertEqual(st,201,j);self.assertTrue(j['created']);self.assertFalse(j['duplicate']);self.assertEqual(j['meta_version'],1);self.assertEqual(j['saved_id'],intent)
        after=self.ledger()
        self.assertEqual(len(after['wire_saved_routes']),1)
        for k in ('rides','active','pending','deliveries','routes','wire_registrations','device_epochs'):self.assertEqual(before[k],after[k],k)
        self.assertEqual(next(iter(after['routes'].values()))['category'],'technical')   # not promoted
        self.assertEqual(blobs,sorted(p.name for p in self.i.service.ledger.blobs.iterdir()));self.assertEqual(nav,(self.n.idx,self.n.state,self.n.rows))
        e=after['wire_saved_routes'][intent];self.assertEqual((e['profile'],e['archived'],e['device_id']),('normal',False,self.a['device_id']));self.assertEqual(e['blob_sha256'],inspect_ntr(A)['blob_sha256'])
    def test_S01_explicit_pair(self):
        r=self.register(self.a['token']);st,j,_,_=self.create(self.a['token'],route_id=r['route_id'],revision=r['revision']);self.assertEqual((st,j['route_id'],j['revision']),(201,r['route_id'],r['revision']))
    def test_S02_replay_after_commit_and_restart(self):
        self.register(self.a['token']);intent,b=self.sv();raw=dump(b)
        st,j,_=self.put(self.a['token'],intent,b,raw);self.assertEqual(st,201)
        self.srv.shutdown();self.srv.server_close();self.th.join();self.i.close()
        self.i=Integration(self.n,self.root,lambda x:x['blob']);self.i.service.clock_ms=self.clock
        self.srv=http.server.ThreadingHTTPServer(('127.0.0.1',0),self.handler());self.port=self.srv.server_port;self.th=threading.Thread(target=self.srv.serve_forever,daemon=True);self.th.start()
        st2,j2,_=self.put(self.a['token'],intent,b,raw);self.assertEqual(st2,200)
        for k in ('saved_id','route_id','revision','blob_sha256','geometry_sha256','meta_version'):self.assertEqual(j[k],j2[k])
        self.assertTrue(j2['duplicate']);self.assertFalse(j2['created']);self.assertEqual(len(self.ledger()['wire_saved_routes']),1)
    def test_S03_rejections_have_zero_effects(self):
        self.register(self.a['token']);tok=self.a['token'];before=self.led()
        intent,b=self.sv()
        cases=[('path_body_mismatch',lambda:self.put(tok,u(),b),400),
               ('request_id_not_derived',lambda:self.put(tok,intent,dict(b,request_id=u()))[:2],400),
               ('header_mismatch',lambda:self.put(tok,intent,b,headers=[('X-Request-Id',u())]),400),
               ('no_header',lambda:self.put(tok,intent,b,headers=[]),400),
               ('dup_header',lambda:self.put(tok,intent,b,dup=[('X-Request-Id',b['request_id'])]),400),
               ('dup_content_type',lambda:self.put(tok,intent,b,headers=[('X-Request-Id',b['request_id']),('Content-Type','application/json'),('Content-Type','application/json')]),400),
               ('dup_key',lambda:self.put(tok,intent,b,raw=dump(b)[:-1]+b',"name":"x"}'),400),
               ('bool_revision',lambda:self.put(tok,intent,dict(b,route_id=u(),revision=True)),400),
               ('revision_zero',lambda:self.put(tok,intent,dict(b,route_id=u(),revision=0)),400),
               ('pair_half',lambda:self.put(tok,intent,dict(b,route_id=u())),400),
               ('extra_field',lambda:self.put(tok,intent,dict(b,x=1)),400),
               ('missing_field',lambda:self.put(tok,intent,{k:v for k,v in b.items() if k!='name'}),400),
               ('uppercase_hash',lambda:self.put(tok,intent,dict(b,blob_sha256=b['blob_sha256'].upper())),400),
               ('name_control',lambda:self.put(tok,intent,dict(b,name='a\nb')),400),
               ('name_empty',lambda:self.put(tok,intent,dict(b,name='   ')),400),
               ('name_121',lambda:self.put(tok,intent,dict(b,name='x'*121)),400),
               ('created_at_bool',lambda:self.put(tok,intent,dict(b,created_at_ms=True)),400),
               ('too_large',lambda:self.put(tok,intent,b,raw=dump(dict(b,name='x'*(300*1024)))),413),
               ('bad_ctype',lambda:self.req('PUT',PREFIX+'saved-route/'+intent,dump(b),tok,[('X-Request-Id',b['request_id']),('Content-Type','text/plain')]),415)]
        for name,fn,code in cases:
            r=fn();self.assertEqual(r[0],code,(name,r[1]));self.assertEqual(self.led(),before,name)
        # name of 120 unicode chars is accepted, trimmed
        st,j,_,_=self.create(tok,name='  '+'ż'*120+'  ');self.assertEqual(st,201,j)
        e=next(iter(self.ledger()['wire_saved_routes'].values()));self.assertEqual(e['name'],'ż'*120)
    def test_S03_different_payload_same_request_is_409(self):
        self.register(self.a['token']);intent,b=self.sv();self.assertEqual(self.put(self.a['token'],intent,b)[0],201)
        before=self.led();st,j,_=self.put(self.a['token'],intent,dict(b,name='Inna'));self.assertEqual((st,j['code']),(409,'idempotency_conflict'));self.assertEqual(self.led(),before)
    def test_S04_two_intents_two_entries_replay_one(self):
        self.register(self.a['token']);i1,b1=self.sv();i2,b2=self.sv()
        for i,b in ((i1,b1),(i2,b2),(i1,b1)):self.put(self.a['token'],i,b)
        self.assertEqual(len(self.ledger()['wire_saved_routes']),2)
    def test_S04_concurrent_double_tap(self):
        self.register(self.a['token']);intent,b=self.sv();out=[]
        ts=[threading.Thread(target=lambda:out.append(self.put(self.a['token'],intent,b)[0])) for _ in range(8)]
        [t.start() for t in ts];[t.join() for t in ts]
        self.assertEqual(sorted(out),[200]*7+[201]);self.assertEqual(len(self.ledger()['wire_saved_routes']),1)
    def test_S05_422_does_not_consume_request_then_replay_frozen_bytes(self):
        intent,b=self.sv();raw=dump(b);before=self.led();reqs=len(self.ledger()['requests'])
        st,j,_=self.put(self.a['token'],intent,b,raw);self.assertEqual((st,j['code']),(422,'blob_unknown'));self.assertEqual(self.led(),before)
        self.register(self.a['token']);d=self.ledger();self.assertEqual((d['rides'],d['active'],d['pending'],d['deliveries']),({},{},{},{}))
        st,j,_=self.put(self.a['token'],intent,b,raw);self.assertEqual(st,201);self.assertEqual(j['blob_sha256'],b['blob_sha256'])
        st,j,_=self.put(self.a['token'],intent,b,raw);self.assertEqual(st,200)
        d2=self.ledger();self.assertEqual((d2['rides'],d2['active'],d2['pending'],d2['deliveries']),({},{},{},{}))
    def test_S06_foreign_and_forged(self):
        ra=self.register(self.a['token']);self.register(self.b['token'],B);tok=self.b['token'];before=self.led()
        # B names A's pair: 403 without confirming existence; null pair with A's blob: 422 (no global lookup)
        st,j,_,_=self.create(tok,A,route_id=ra['route_id'],revision=ra['revision']);self.assertEqual((st,j['code']),(403,'revision_not_authorized'))
        st,j,_,_=self.create(tok,A);self.assertEqual((st,j['code']),(422,'blob_unknown'))
        self.assertNotIn(ra['route_id'],json.dumps(j))
        st,j,_,_=self.create(tok,A,route_id=u(),revision=1);self.assertEqual((st,j['code']),(403,'revision_not_authorized'))
        st,j,_,_=self.create(tok,A,blob_sha256='c'*64,geometry_sha256='d'*64);self.assertEqual((st,j['code']),(422,'blob_unknown'))
        self.assertEqual(self.led(),before)
        # own pair, but blob hash of another artifact / wrong geometry: 409, not a silent save
        rb=self.register(self.a['token'],B)
        st,j,_,_=self.create(self.a['token'],B,route_id=ra['route_id'],revision=ra['revision']);self.assertEqual((st,j['code']),(409,'revision_conflict'))
        st,j,_,_=self.create(self.a['token'],A,geometry_sha256=inspect_ntr(B)['geometry_sha256']);self.assertEqual((st,j['code']),(409,'revision_conflict'))
        self.assertEqual(len(self.ledger()['wire_saved_routes']),0)
    def test_S06_ambiguous_revision(self):
        r=self.register(self.a['token']);s=self.ledger();d=self.i.service
        with d.ledger.lock:
            st=d._load();st['wire_registrations'][self.a['device_id']].clear()
            for k in (1,2):
                did=u();st['deliveries'][did]=dict(delivery_id=did,device=self.a['device_id'],route_id=r['route_id'],revision=1,blob_sha256=r['blob_sha256'],geometry_sha256=r['geometry_sha256'],state='APPLIED')
            st['routes']['00000000-0000-4000-8000-000000000001']={'head':1,'archived':False,'category':'technical','revisions':{'1':dict(st['routes'][r['route_id']]['revisions']['1'],route_id='00000000-0000-4000-8000-000000000001')}}
            did=u();st['deliveries'][did]=dict(delivery_id=did,device=self.a['device_id'],route_id='00000000-0000-4000-8000-000000000001',revision=1,blob_sha256=r['blob_sha256'],geometry_sha256=r['geometry_sha256'],state='APPLIED');d._save(st)
        st,j,_,_=self.create(self.a['token']);self.assertEqual((st,j['code']),(409,'ambiguous_revision'))
    def test_S07_old_revision_stays_pinned(self):
        self.n.save(4,100);c1=self.i.capture(4,'tabletA')
        st,j,_,_=self.create(self.a['token'],A_of(self.n,4),route_id=c1['route_id'],revision=1);self.assertEqual(st,201,j);sid=j['saved_id']
        self.n.save(4,101,B);c2=self.i.capture(4,'tabletA');self.assertEqual((c2['route_id'],c2['revision']),(c1['route_id'],2))
        st,data,h=self.req('GET',PREFIX+'saved-route/'+sid+'/blob',token=self.a['token']);self.assertEqual(st,200);self.assertEqual(data,self.i.service.ledger.read_blob(c1['route_id'],1))
        self.assertEqual((h['X-Revision'],h['X-Route-Id'],h['Content-Type']),('1',c1['route_id'],'application/octet-stream'))
        self.assertEqual(h['X-Blob-Sha256'],sha(data))
    def test_S08_update_archive_cas(self):
        j,intent,b=self.mk();tok=self.a['token'];r2=self.register(tok,B);base=PREFIX+'saved-route/'+intent
        def upd(**kw):
            body=dict(request_id=u(),expected_meta_version=1,name='Nowa',route_id=r2['route_id'],revision=r2['revision'],blob_sha256=r2['blob_sha256'],geometry_sha256=r2['geometry_sha256']);body.update(kw);return body
        routes_before=self.ledger()['routes']
        u1=upd();st,o,_=self.req('POST',base+'/update',u1,tok);self.assertEqual((st,o['meta_version'],o['revision']),(200,2,r2['revision']))
        st,o2,_=self.req('POST',base+'/update',u1,tok);self.assertEqual((st,o2['meta_version'],o2['duplicate']),(200,2,True))
        e=self.ledger()['wire_saved_routes'][intent];self.assertEqual((e['meta_version'],len(e['history']),e['history'][0]['blob_sha256']),(2,1,b['blob_sha256']))
        self.assertEqual({k:self.ledger()['routes'][k] for k in routes_before},routes_before)
        st,o,_=self.req('POST',base+'/update',upd(),tok);self.assertEqual((st,o['code'],o['meta_version']),(409,'stale_saved_version',2))
        st,o,_=self.req('POST',base+'/update',dict(u1,name='Zmieniona'),tok);self.assertEqual((st,o['code']),(409,'idempotency_conflict'))
        # foreign saved id looks missing; foreign pair is not authorized
        self.assertEqual(self.req('POST',base+'/update',upd(expected_meta_version=2),self.b['token'])[0],404)
        rb=self.register(self.b['token']);bad=upd(expected_meta_version=2,route_id=rb['route_id'],revision=rb['revision'],blob_sha256=rb['blob_sha256'],geometry_sha256=rb['geometry_sha256'])
        st,o,_=self.req('POST',base+'/update',bad,tok);self.assertEqual((st,o['code']),(403,'revision_not_authorized'))
        a1=dict(request_id=u(),expected_meta_version=2,archived=True)
        st,o,_=self.req('POST',base+'/archive',a1,tok);self.assertEqual((st,o['meta_version'],o['archived']),(200,3,True));self.assertEqual(self.req('POST',base+'/archive',a1,tok)[1]['meta_version'],3)
        self.assertEqual({k:self.ledger()['routes'][k] for k in routes_before},routes_before)   # underlying route.archived untouched
        st,o,_=self.req('POST',base+'/update',upd(expected_meta_version=3),tok);self.assertEqual((st,o['code']),(409,'archived_saved'))
        st,o,_=self.req('GET',PREFIX+'saved-routes',token=tok);self.assertEqual(o['items'],[])
        self.assertEqual(self.req('GET',PREFIX+'saved-route/'+intent+'/blob',token=tok)[0],200)   # owner may read archived
        st,o,_=self.req('POST',base+'/archive',dict(request_id=u(),expected_meta_version=3,archived=False),tok);self.assertEqual((st,o['meta_version']),(200,4))
        self.assertEqual(len(self.req('GET',PREFIX+'saved-routes',token=tok)[1]['items']),1)
        st,o,_=self.req('POST',base+'/archive',dict(request_id=u(),expected_meta_version=4,archived=False),tok);self.assertEqual((st,o['code']),(409,'already_in_state'))
    def test_S08_archive_refused_when_referenced(self):
        j,intent,b=self.mk();tok=self.a['token'];d=self.i.service
        ev=dict(request_id=u(),session_id=u(),session_generation=1,seq=1,kind='start',route_id=j['route_id'],revision=j['revision'],blob_sha256=j['blob_sha256'],result_id=u(),source='local',client_ts_ms=1)
        self.assertEqual(self.req('POST',PREFIX+'ride/event',ev,tok)[0],200)
        base=PREFIX+'saved-route/'+intent;st,o,_=self.req('POST',base+'/archive',dict(request_id=u(),expected_meta_version=1,archived=True),tok);self.assertEqual((st,o['code']),(409,'referenced'))
        self.assertFalse(self.ledger()['wire_saved_routes'][intent]['archived'])
        ev2=dict(ev,request_id=u(),seq=2,kind='end');self.assertEqual(self.req('POST',PREFIX+'ride/event',ev2,tok)[0],200)
        self.assertEqual(self.req('POST',base+'/archive',dict(request_id=u(),expected_meta_version=1,archived=True),tok)[0],200)   # finished history does not block
    def test_S08_owner_update_archive_deliver(self):
        j,intent,b=self.mk();r2=self.register(self.a['token'],B);base='saved-route/'+intent
        body=dict(request_id=u(),expected_meta_version=1,name='Owner',route_id=r2['route_id'],revision=r2['revision'],blob_sha256=r2['blob_sha256'],geometry_sha256=r2['geometry_sha256'])
        st,o=self.own('POST',base+'/update',body)[:2];self.assertEqual((st,o['meta_version']),(200,2),o)
        self.assertEqual(self.own('POST',base+'/update',body)[1]['duplicate'],True)
        st,o=self.own('POST',base+'/update',dict(body,request_id=u()))[:2];self.assertEqual((st,o['code']),(409,'stale_saved_version'))
        st,data,h=self.req('GET',OWN+base+'/blob',owner=True,proof=False);self.assertEqual((st,data),(200,B))
        st,o=self.own('POST',base+'/deliver',dict(request_id=u(),device_id=self.b['device_id']))[:2];self.assertEqual(st,200,o);self.assertEqual(o['delivery']['route_id'],r2['route_id'])
        st,o=self.req('GET',PREFIX+'delivery',token=self.b['token'])[:2];self.assertEqual(o['delivery']['revision'],r2['revision'])   # rights = delivery, not saved_id
        self.assertEqual(self.req('GET',PREFIX+'saved-route/'+intent+'/blob',token=self.b['token'])[0],404)
        self.assertEqual(self.own('POST',base+'/archive',dict(request_id=u(),expected_meta_version=2,archived=True))[0],409)   # referenced by pending delivery
        self.assertEqual(self.req('POST',OWN+base+'/archive',dict(request_id=u(),expected_meta_version=2,archived=True),proof=False)[0],403)   # no owner secret
    def test_S09_auth_and_capability(self):
        j,intent,b=self.mk();tok=self.a['token'];base=PREFIX+'saved-route/'
        i2,b2=self.sv()
        self.assertEqual(self.put(None,i2,b2)[0],401);self.assertEqual(self.put('x'*43,i2,b2)[0],401)
        st,o,_=self.req('PUT',base+i2,dump(b2),tok,[('X-Request-Id',b2['request_id'])],proof=False)   # no proxy proof: not v2 at all
        self.assertNotEqual(st,201)
        # no routes:save grant -> 403 forbidden, nothing written
        c=self.i.issue('legacy1');before=self.led();st,o,_=self.put(c['token'],i2,b2);self.assertEqual((st,o['code']),(403,'forbidden'));self.assertEqual(self.led(),before)
        self.assertEqual(self.req('GET',PREFIX+'saved-routes',token=c['token'])[0],403)
        # capability visibility
        st,o,_=self.req('GET','/api/nav/ping',token=tok);self.assertEqual(st,200);self.assertIn('saved_route_v1',o['capabilities'])
        st,o,_=self.req('GET','/api/nav/ping',token=c['token']);self.assertNotIn('saved_route_v1',o['capabilities'])
        st,o,_=self.req('GET',PREFIX+'identity',token=tok);self.assertEqual((o['device_id'],o['identity_version']),(self.a['device_id'],1));self.assertIn('saved_route_v1',o['capabilities']);self.assertNotIn('profile',o)
        st,o,_=self.req('GET','/api/nav/ping');self.assertEqual(o,{'legacy':True})   # anonymous legacy ping untouched
        # grant revoke -> capability disappears, stored saved rows stay
        self.grant(self.a,False);self.assertNotIn('saved_route_v1',self.req('GET','/api/nav/ping',token=tok)[1]['capabilities']);self.assertEqual(self.req('GET',PREFIX+'saved-routes',token=tok)[0],403)
        self.assertEqual(len(self.ledger()['wire_saved_routes']),1);self.grant(self.a,True)
        # token rotation keeps grant; old token dead
        x=self.i.issue('tabletA',True);self.assertEqual(self.req('GET',PREFIX+'saved-routes',token=tok)[0],401);st,o,_=self.req('GET',PREFIX+'saved-routes',token=x['token']);self.assertEqual((st,len(o['items'])),(200,1))
        # foreign intent (alias/other device): 409 without owner identification
        self.register(self.b['token']);before=self.led();st,o,_=self.put(self.b['token'],intent,b);self.assertEqual((st,o['code']),(409,'intent_owned_by_other_device'));self.assertNotIn(self.a['device_id'],json.dumps(o));self.assertEqual(self.led(),before)
        # revoke -> 401
        self.i.service.owner_revoke(self.b['device_id']);self.assertEqual(self.req('GET',PREFIX+'saved-routes',token=self.b['token'])[0],401)
    def test_S09_dual_credential_ping_gets_device_for_capabilities(self):
        # navapi (HA-B) must advertise via service.capabilities(p1_device); here: the contract the helper provides.
        self.assertIn('saved_route_v1',self.i.service.capabilities(self.a['device_id']));self.assertNotIn('saved_route_v1',self.i.service.capabilities());self.assertNotIn('saved_route_v1',self.i.service.capabilities(u()))
        type(self).dual=True
        try:
            self.legacy_called=False;st,o,_=self.req('GET','/api/nav/ping',token=self.a['token']);self.assertTrue(self.legacy_called)
        finally:type(self).dual=False
    def test_S09_https_required(self):
        st,o,_=self.req('GET',PREFIX+'saved-routes',token=self.a['token'],proof=False);self.assertNotEqual(st,200)
        st,o,_=self.req('GET',PREFIX+'saved-routes',token=self.a['token'],headers=[('X-Forwarded-Proto','https'),('X-Apex-Proxy-Proof','wrong')],proof=False);self.assertNotEqual(st,200)
    def test_S12_failures_fail_closed(self):
        self.register(self.a['token']);intent,b=self.sv();before=self.led()
        with patch.object(route_v2,'atomic_bytes',side_effect=OSError('disk full')):st,o,_=self.put(self.a['token'],intent,b)
        self.assertEqual((st,o['code']),(503,'ledger_unavailable'));self.assertEqual(self.led(),before)
        st,o,_=self.put(self.a['token'],intent,b);self.assertEqual(st,201);self.assertEqual(len(self.ledger()['wire_saved_routes']),1)
        # wrong type for saved map: 503 and the file is NOT replaced by an empty ledger
        d=self.ledger();d['wire_saved_routes']=[];self.i.service.ledger.path.write_bytes(canonical(d));bad=self.led()
        for m,p,body in (('GET',PREFIX+'saved-routes',None),('PUT',PREFIX+'saved-route/'+u(),None)):
            st,o,_=self.req(m,p,body if body else (dump(self.sv()[1]) if m=='PUT' else None),self.a['token'],[('X-Request-Id',u())] if m=='PUT' else ());self.assertEqual(st,503)
        self.assertEqual(self.led(),bad)
    def test_S12_ledger_capacity_refuses(self):
        self.register(self.a['token']);intent,b=self.sv();before=self.led()
        with patch.object(route_v2,'MAX_LEDGER',len(before)+10):st,o,_=self.put(self.a['token'],intent,b)
        self.assertEqual(st,503);self.assertEqual(self.led(),before)
    def test_S13_pagination_and_blob_authorization(self):
        ids=[]
        self.register(self.a['token']);self.register(self.b['token'])
        for k in range(7):
            st,j,_,_=self.create(self.a['token'],name='T%d'%k);self.assertEqual(st,201);ids.append(j['saved_id'])
        sb=self.create(self.b['token'])[1]['saved_id'];tok=self.a['token'];seen=[];cur=None;pages=0
        while True:
            q='?limit=3'+('&cursor='+cur if cur else '');st,o,_=self.req('GET',PREFIX+'saved-routes'+q,token=tok);self.assertEqual(st,200)
            self.assertEqual((o['schema'],o['ok']),(1,True));seen+=[x['saved_id'] for x in o['items']];pages+=1;cur=o['next_cursor']
            if not cur:break
        self.assertEqual((pages,seen),(3,ids[::-1]));self.assertNotIn(sb,seen)
        it=o['items'][-1];self.assertEqual(set(it),{'saved_id','name','revision','route_id','blob_sha256','geometry_sha256','distance_m','duration_s','archived','meta_version','saved_at_ms'})
        self.assertEqual(it['distance_m'],inspect_ntr(A)['distance_m'])
        for bad in ('?limit=0','?limit=101','?limit=x','?cursor=@@','?cursor=','?x=1','?limit=1&limit=2','?include_archived=2'):
            self.assertEqual(self.req('GET',PREFIX+'saved-routes'+bad,token=tok)[0],400,bad)
        self.assertEqual(self.req('GET',PREFIX+'saved-routes?limit=100&include_archived=1',token=tok)[0],200)
        self.assertEqual(self.req('GET',PREFIX+'saved-route/'+sb+'/blob',token=tok)[0],404)
        self.assertEqual(self.req('GET',PREFIX+'saved-route/'+u()+'/blob',token=tok)[0],404)
        st,data,h=self.req('GET',PREFIX+'saved-route/'+ids[0]+'/blob',token=tok);self.assertEqual((st,data),(200,A))
        self.assertEqual(self.req('GET',PREFIX+'saved-routes?limit=1',token=self.b['token'])[1]['items'][0]['saved_id'],sb)
        # a tampered blob file is a 503, never replaced
        p=self.i.service.ledger.blobs/(inspect_ntr(A)['blob_sha256']+'.ntr');p.write_bytes(p.read_bytes()[:-1]+bytes([p.read_bytes()[-1]^255]))
        self.assertEqual(self.req('GET',PREFIX+'saved-route/'+ids[0]+'/blob',token=tok)[0],503)

def A_of(nav,rid):return nav.rows[rid]['blob']

class SavedDisabled(Base):
    saved_flag=False
    def test_S09_feature_off(self):
        st,o,_=self.req('GET',PREFIX+'saved-routes',token=self.a['token']);self.assertEqual((st,o['code']),(404,'capability_off'))
        self.register(self.a['token']);intent,b=self.sv();before=self.led();st,o,_=self.put(self.a['token'],intent,b);self.assertEqual((st,o['code']),(404,'capability_off'));self.assertEqual(self.led(),before)
        self.assertNotIn('saved_route_v1',self.req('GET','/api/nav/ping',token=self.a['token'])[1]['capabilities'])
        self.assertNotIn('capabilities',self.req('GET',PREFIX+'identity',token=self.a['token'])[1])
        st,o=self.own('GET','library')[:2];self.assertEqual(st,200);self.assertFalse(o['saved_routes_status']['enabled'])   # owner view works, shows disabled
        self.assertEqual(self.own('POST','saved-route/'+u()+'/archive',dict(request_id=u(),expected_meta_version=1,archived=True))[0],404)
    def test_config_validation(self):
        for kw in (dict(saved_routes_enabled='yes'),dict(saved_routes_enabled=1)):
            settings(self.root,**kw)
            with self.assertRaises(ValueError):config(self.root)
        p=Path(self.root)/'apex-route-v2.json';p.write_bytes(canonical({'enabled':False,'saved_routes_enabled':True}));p.chmod(0o600)
        with self.assertRaises(ValueError):config(self.root)

class Library(Base):
    def test_U01_not_flooded_by_technical(self):
        for k in range(11):self.register(self.a['token'],A if k==0 else bytes(bytearray(A)))   # same blob: one technical row
        blobs=[]
        for k in range(11):
            b=bytearray(B);struct.pack_into('<I',b,8,1000+k)   # legacy id differs -> different blob, same shape
            blobs.append(bytes(b));self.register(self.a['token'],bytes(b))
        for k in range(3):self.create(self.a['token'],blobs[k],name='Z%d'%k)
        self.n.save(7,5,saved=True,name='Legacy saved');self.n.save(8,5,saved=False,name='Legacy unknown');self.n.save(9,5,saved=False,name='Legacy tech');self.n.idx['routes'][-1]['library_technical']=True
        self.n.save(10,5,saved=True,name='Legacy archived');self.n.idx['routes'][-1]['library_archived']=True;self.n.idx['current']=8
        st,v,_=self.own('GET','library');self.assertEqual(st,200);self.assertEqual(v['schema'],2)
        rows={r['key']:r for r in v['rows']};self.assertEqual(len(rows),len(v['rows']))
        sec=lambda kind,s_:[r for r in v['rows'] if r['row_kind']==kind and r['section']==s_]
        self.assertEqual(len(sec('v2_saved','saved')),3);self.assertTrue(all(r['section']!='saved' for r in v['rows'] if r['row_kind']=='v2_owner'))
        self.assertEqual(rows['legacy:7']['section'],'saved');self.assertEqual(rows['legacy:8']['section'],'in_use');self.assertTrue(rows['legacy:8']['in_use']);self.assertEqual(rows['legacy:9']['section'],'technical');self.assertEqual(rows['legacy:10']['section'],'archive')
        self.assertEqual([r['key'] for r in v['rows']].count('legacy:8'),1)       # in_use is a mark, not a second row
        for k in ('sections','legacy','deletion_allowed','legacy_included'):self.assertIn(k,v)
        for k in ('saved','in_use','review','technical','archive','ride_history'):self.assertIn(k,v['sections'])
        self.assertTrue(all(r['key'].split(':')[0] in ('legacy','v2-owner','v2-saved') for r in v['rows']))
        self.assertEqual(v['counts']['saved'],4)
        dumped=json.dumps(v);self.assertNotIn(self.a['token'],dumped);self.assertNotIn('token_sha256',dumped);self.assertNotIn('wire_devices',dumped)
    def test_U02_dedup_only_exact_links(self):
        self.n.save(4,100);cap=self.i.capture(4)
        v=self.own('GET','library')[1];keys=[r['key'] for r in v['rows']]
        self.assertIn('legacy:4',keys);self.assertNotIn('v2-owner:'+cap['route_id'],keys);self.assertEqual(v['hidden_duplicates'][0]['legacy_id'],4)
        self.assertEqual(next(r for r in v['rows'] if r['key']=='legacy:4')['link_state'],'exact')
        # explicit alias of the same revision is NOT a duplicate
        self.register(self.a['token'])
        self.i.service.owner_enqueue(u(),self.a['device_id'],cap['route_id'],cap['revision']);st,j,_,_=self.create(self.a['token'],A_of(self.n,4),route_id=cap['route_id'],revision=1);self.assertEqual(st,201,j)
        v=self.own('GET','library')[1];self.assertIn('v2-saved:'+j['saved_id'],[r['key'] for r in v['rows']])
        # legacy moved on (different version/blob) without capture: both visible, flagged, nothing disappears
        self.n.save(4,101,B);v=self.own('GET','library')[1];keys={r['key']:r for r in v['rows']}
        self.assertEqual(keys['legacy:4']['link_state'],'mismatch');self.assertIn('v2-owner:'+cap['route_id'],keys);self.assertEqual(keys['v2-owner:'+cap['route_id']]['section'],'review');self.assertEqual(v['hidden_duplicates'],[])
        # same name/km but unlinked row: no dedup by name
        self.n.save(5,1,A,name='Synthetic route');v=self.own('GET','library')[1];self.assertIn('legacy:5',[r['key'] for r in v['rows']])
        # same version but altered file on disk: link not exact
        self.n.save(4,100);v=self.own('GET','library')[1];self.assertEqual(next(r for r in v['rows'] if r['key']=='legacy:4')['link_state'],'exact')
        self.n.rows[4]['blob']=B;v=self.own('GET','library')[1];self.assertEqual(next(r for r in v['rows'] if r['key']=='legacy:4')['link_state'],'mismatch')   # R8.2.1: pack_ntr(route)!=NTR on disk -> not exact, even though the file itself is unchanged
        Path(self.n.route_path(4,'ntr')).write_bytes(B);v=self.own('GET','library')[1];self.assertEqual(next(r for r in v['rows'] if r['key']=='legacy:4')['link_state'],'mismatch')
    def test_U03_owner_authorization(self):
        for hdr in ((),(('X-Apex-Owner','wrong'*8),)):
            st,o,_=self.req('GET',OWN+'library',headers=hdr,proof=False);self.assertEqual((st,o['code']),(403,'owner_required'))
        self.assertEqual(self.req('GET',OWN+'library/test',proof=False)[0],403)
        self.assertEqual(self.req('POST',OWN+'device/issue-test',dict(request_id=u(),label='x'),proof=False)[0],403)
        self.assertEqual(self.req('POST',OWN+'device/save-grant',dict(request_id=u(),device_id=u(),enabled=True),proof=False)[0],403)
        self.assertEqual(self.own('GET','library')[0],200)

class OnlineProfile(Base):
    def issue(self,label='Kolega'):
        rid=u();st,o,_=self.own('POST','device/issue-test',dict(request_id=rid,label=label));return rid,st,o
    def test_O01_issue_test_no_legacy_effects(self):
        nav=copy.deepcopy((self.n.state,self.n.idx));bind=self.ledger().get('legacy_bindings')
        rid,st,o=self.issue();self.assertEqual(st,200,o);self.assertEqual((o['status'],o['profile'],o['label']),('issued','test','Kolega'));tok=o['token'];dev=o['device_id']
        self.assertEqual(self.ledger()['legacy_bindings'],bind);self.assertEqual(nav,(self.n.state,self.n.idx));self.assertIsNone(self.i.legacy_device(dev));self.assertEqual(len(self.n.state['urzadzenia']),3)
        rec=self.ledger()['wire_devices'][dev];self.assertEqual((rec['profile'],rec['grants']),('test',['routes:save']))
        # replay (lost response): same device, no second device, no token
        st,o2,_=self.own('POST','device/issue-test',dict(request_id=rid,label='Kolega'));self.assertEqual((st,o2['status'],o2['device_id']),(200,'token_already_issued',dev));self.assertNotIn('token',o2)
        self.assertEqual(sum(1 for r in self.ledger()['wire_devices'].values() if r.get('profile')=='test'),1)
        self.assertEqual(self.own('POST','device/issue-test',dict(request_id=rid,label='Inny'))[1]['code'],'idempotency_conflict')
        # token only as hash anywhere under the data root
        for p in self.root.rglob('*'):
            if p.is_file():self.assertNotIn(tok.encode(),p.read_bytes(),p)
        st,o,_=self.req('GET',PREFIX+'identity',token=tok);self.assertEqual((st,o['device_id'],o['profile']),(200,dev,'test'));self.assertIn('saved_route_v1',o['capabilities'])
        # rotate keeps profile+grant, new token once, replay does not reissue
        rr=u();st,r1,_=self.own('POST','device/rotate-test',dict(request_id=rr,device_id=dev));self.assertEqual((st,r1['status']),(200,'rotated'));t2=r1['token'];self.assertNotEqual(t2,tok)
        self.assertEqual(self.own('POST','device/rotate-test',dict(request_id=rr,device_id=dev))[1]['status'],'token_already_issued')
        self.assertEqual(self.req('GET',PREFIX+'identity',token=tok)[0],401);self.assertEqual(self.req('GET',PREFIX+'identity',token=t2)[1]['profile'],'test')
        self.assertEqual(self.own('POST','device/rotate-test',dict(request_id=u(),device_id=self.a['device_id']))[0],404)   # normal devices are not rotated here
        # revoke
        self.assertEqual(self.own('POST','device/revoke',dict(device_id=dev))[0],200);self.assertEqual(self.req('GET',PREFIX+'identity',token=t2)[0],401)
        # label validation, test-grant immutability, normal grant
        for bad in ('','  ','x'*41,'a\nb',7):self.assertEqual(self.issue(bad)[1],400,bad)
        self.assertEqual(self.own('POST','device/save-grant',dict(request_id=u(),device_id=dev,enabled=False))[1]['code'],'test_profile_fixed')
        self.assertEqual(self.own('POST','device/save-grant',dict(request_id=u(),device_id=u(),enabled=True))[1]['code'],'unknown_device')
    def test_O01_save_grant_idempotent(self):
        c=self.i.issue('legacy1');rid=u();body=dict(request_id=rid,device_id=c['device_id'],enabled=True)
        self.assertEqual(self.own('POST','device/save-grant',body)[1]['enabled'],True);self.assertTrue(self.own('POST','device/save-grant',body)[1]['duplicate']);self.assertEqual(self.ledger()['wire_devices'][c['device_id']]['grants'],['routes:save'])
    def test_O01_test_limit_not_affected_and_no_dev_seen(self):
        before=copy.deepcopy(self.n.state)
        for k in range(3):self.issue('t%d'%k)
        self.assertEqual(self.n.state,before)
    def test_O02_isolation(self):
        ra=self.register(self.a['token']);_,st,o=self.issue();tt,td=o['token'],o['device_id']
        # normal data
        self.n.save(4,100);cap=self.i.capture(4,'tabletA');ja,ia,ba=self.mk(self.b,B)
        # test dev: own registration + saved are test profile
        rt=self.register(tt);st,j,_,_=self.create(tt);self.assertEqual(st,201);sid=j['saved_id'];self.assertEqual(self.ledger()['wire_saved_routes'][sid]['profile'],'test')
        self.assertEqual(self.ledger()['routes'][rt['route_id']]['profile'],'test')
        # cannot touch normal records
        self.assertEqual(self.req('GET',PREFIX+'saved-route/'+ia+'/blob',token=tt)[0],404)
        st,o,_,_=self.create(tt,A,route_id=ra['route_id'],revision=ra['revision']);self.assertEqual(st,403)
        self.assertEqual(self.req('GET',PREFIX+'delivery',token=tt)[1]['delivery'],None)
        # owner cannot cross-deliver
        st,o=self.own('POST','saved-route/'+ia+'/deliver',dict(request_id=u(),device_id=td))[:2];self.assertEqual((st,o['code']),(403,'profile_mismatch'))
        st,o=self.own('POST','saved-route/'+sid+'/deliver',dict(request_id=u(),device_id=self.a['device_id']))[:2];self.assertEqual((st,o['code']),(403,'profile_mismatch'))
        self.assertEqual(list(self.ledger()['pending']),[self.a['device_id']])   # only the normal capture delivery
        st,o=self.own('POST','saved-route/'+sid+'/deliver',dict(request_id=u(),device_id=td))[:2];self.assertEqual(st,200,o)   # test route to test device only
        # candidates / traffic / owner track ops denied (fail closed)
        for p in ('route/candidate','traffic/advisory'):
            st,o,_=self.req('POST',PREFIX+p,{},tt);self.assertEqual((st,o['code']),(403,'test_profile_denied'),p)
        self.assertEqual(self.req('GET',PREFIX+'route/candidate/'+u()+'/blob',token=tt)[1]['code'],'test_profile_denied')
        # never reaches legacy ping even with both credentials
        self.legacy_called=False;st,o,_=self.req('GET','/api/nav/ping',token=tt);self.assertEqual(st,200);self.assertFalse(self.legacy_called);self.assertIn('capabilities',o)
        self.assertIsNone(self.i.legacy_device(td));self.assertNotIn(td,self.n.state.get('urzadzenia',{}))
        # test rides are test-marked and hidden from owner history
        ev=dict(request_id=u(),session_id=u(),session_generation=1,seq=1,kind='start',route_id=rt['route_id'],revision=rt['revision'],blob_sha256=rt['blob_sha256'],result_id=u(),source='local',client_ts_ms=1)
        self.assertEqual(self.req('POST',PREFIX+'ride/event',ev,tt)[0],200)
        v=self.own('GET','library')[1];dumped=json.dumps(v)
        self.assertNotIn(sid,dumped);self.assertNotIn(rt['route_id'],dumped);self.assertNotIn(td,dumped);self.assertEqual(v['sections']['ride_history'],[]);self.assertTrue(v['test_profile_hidden'])
        t=self.own('GET','library/test')[1];self.assertEqual(t['profile'],'test');self.assertEqual([x['saved_id'] for x in t['saved']],[sid]);self.assertEqual([d['device_id'] for d in t['devices']],[td]);self.assertNotIn('token',json.dumps(t))
        self.assertEqual(self.i.library()['sections']['in_use'] and [x for x in self.i.library()['sections']['in_use'] if x['route_id']==rt['route_id']],[])
        # owner track link on test sessions is refused
        j=dict(request_id=u(),device_id=td,session_id=ev['session_id'],ride_number=1,clock_offset_ms=0);st,o=self.own('POST','track/link',j)[:2];self.assertEqual((st,o['code']),(403,'test_profile_denied'))

if __name__=='__main__':unittest.main()
