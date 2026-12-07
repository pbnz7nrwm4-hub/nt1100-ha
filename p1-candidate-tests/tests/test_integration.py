import copy, http.client, http.server, json, os, secrets, shutil, ssl, struct, subprocess, sys, tempfile, threading, unittest
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'ha'/'nt1100_jazdy' if (ROOT/'ha'/'nt1100_jazdy').is_dir() else ROOT.parent/'nt1100_jazdy'))
from route_integrity import inspect_ntr, sha, canonical
from route_v2 import WireError, new_id
from route_v2_integration import Integration, config, secure_transport, protected_legacy
A=(ROOT/'fixtures/trasa.ntr').read_bytes();B=(ROOT/'fixtures/demo.ntr').read_bytes()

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
    def save(self,rid,version,blob=A,saved=True):
        b=bytearray(blob);struct.pack_into('<II',b,8,rid,version);b=bytes(b)
        Path(self.route_path(rid,'ntr')).write_bytes(b);self.rows[rid]={'id':rid,'version':version,'zapisana':saved,'blob':b}
        self.idx['routes']=[x for x in self.idx['routes'] if x['id']!=rid]+[{'id':rid,'version':version,'zapisana':saved,'name':'Synthetic route'}]
        return b

def settings(root,**kw):
    p=Path(root)/'apex-route-v2.json';p.write_bytes(canonical(dict(enabled=True,**kw)));p.chmod(0o600)

def expect(case,code,fn,*a,**kw):
    with case.assertRaises(WireError) as c:fn(*a,**kw)
    case.assertEqual(c.exception.code,code)

class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.n=FakeNav(self.root)
        self.secret=secrets.token_urlsafe(32);settings(self.root,owner_secret_sha256=sha(self.secret.encode()))
        self.i=Integration(self.n,self.root,lambda x:x['blob']);self.a=self.i.issue('tabletA');self.b=self.i.issue('tabletB');self.blob=self.n.save(4,100)
    def tearDown(self):self.i.close();self.tmp.cleanup()
    def call(self,method,path,dev=None,raw=b'',headers=None):
        h={'Authorization':'Bearer '+(dev or self.a)['token'],'Content-Type':'application/json'};h.update(headers or {});return self.i.service.handle(method,'/api/nav/'+path,h,raw,secure=True)
    def test_default_no_new_state(self):
        with tempfile.TemporaryDirectory() as t:
            i=Integration(self.n,t,lambda x:x['blob']);self.assertFalse(i.enabled);self.assertFalse((Path(t)/'apex-route-v2').exists());self.assertIsNone(i.bound('tabletA'))
    def test_config_unsafe_mode_and_proof(self):
        p=self.root/'apex-route-v2.json';p.chmod(0o644)
        with self.assertRaises(ValueError):config(self.root)
        p.chmod(0o600);settings(self.root,proxy_ip='127.0.0.1')
        with self.assertRaises(ValueError):config(self.root)
    def test_bind_and_rotate(self):
        self.assertEqual(self.i.bound('tabletA'),self.a['device_id']);self.assertEqual(self.i.legacy_device(self.a['device_id']),'tabletA')
        expect(self,'device_exists_or_missing',self.i.issue,'tabletA');x=self.i.issue('tabletA',True)
        self.assertEqual(x['device_id'],self.a['device_id']);self.assertNotEqual(x['token'],self.a['token']);self.assertEqual(self.call('GET','ping')[0],401);self.assertEqual(self.call('GET','ping',x)[0],200)
        self.assertNotIn(x['token'].encode(),self.i.service.ledger.path.read_bytes())
    def test_bind_refuses_pending_or_existing_ride(self):
        self.n.state['przesylki']={'legacy1':{'stan':'czeka','rid':4}};expect(self,'legacy_delivery_pending',self.i.issue,'legacy1')
        self.n.state['przesylki']={};self.n.state['jazdy']={'legacy1':{'rid':4}};expect(self,'legacy_ride_present',self.i.issue,'legacy1')
    def test_capture_is_exact_and_nonmutating(self):
        before=copy.deepcopy((self.n.idx,self.n.state,self.n.rows));x=self.i.capture(4);y=self.i.capture(4)
        self.assertEqual((x['route_id'],x['revision']),(y['route_id'],y['revision']));self.assertEqual(self.i.service.ledger.read_blob(x['route_id'],x['revision']),self.blob);self.assertEqual(before,(self.n.idx,self.n.state,self.n.rows))
    def test_capture_enqueue_two_devices(self):
        a=self.i.capture(4,'tabletA');b=self.i.capture(4,'tabletB');self.assertEqual(a['route_id'],b['route_id']);self.assertNotEqual(a['delivery']['delivery_id'],b['delivery']['delivery_id'])
        status,body,_=self.call('GET','v2/delivery/'+a['delivery']['delivery_id']+'/blob');self.assertEqual((status,body),(200,self.blob));self.assertEqual(self.call('GET','v2/delivery/'+a['delivery']['delivery_id']+'/blob',self.b)[0],404)
    def test_capture_enqueue_retry(self):
        req=new_id();a=self.i.capture(4,'tabletA',req);b=self.i.capture(4,'tabletA',req);self.assertEqual(a['delivery'],b['delivery']);self.assertTrue(b['duplicate'])
    def test_new_revision_preserves_old_delivery(self):
        a=self.i.capture(4,'tabletA');bblob=self.n.save(4,101,B);b=self.i.capture(4,'tabletB');self.assertEqual(a['route_id'],b['route_id']);self.assertEqual(b['revision'],2);self.assertEqual(self.call('GET','v2/delivery/'+a['delivery']['delivery_id']+'/blob')[1],self.blob);self.assertEqual(self.call('GET','v2/delivery/'+b['delivery']['delivery_id']+'/blob',self.b)[1],bblob)
    def test_same_version_collision(self):
        self.i.capture(4);self.n.save(4,100,B);expect(self,'legacy_revision_collision',self.i.capture,4)
    def test_rollback_rejected(self):
        self.i.capture(4);self.n.save(4,99);expect(self,'legacy_revision_rollback',self.i.capture,4)
    def test_torn_legacy_pair_rejected(self):
        self.n.rows[4]['blob']=B;expect(self,'legacy_pair_mismatch',self.i.capture,4)
    def test_mismatch_header_rejected(self):
        self.n.idx['routes'][0]['version']=101;expect(self,'legacy_revision_mismatch',self.i.capture,4)
    def test_failed_ledger_write_keeps_previous_delivery(self):
        a=self.i.capture(4,'tabletA');self.n.save(4,101,B)
        with patch.object(self.i.service,'_save',side_effect=OSError('disk full')):
            with self.assertRaises(OSError):self.i.capture(4,'tabletA')
        self.assertEqual(self.call('GET','v2/delivery')[1]['delivery']['delivery_id'],a['delivery']['delivery_id'])
    def test_library_link_and_archive(self):
        r=self.i.capture(4);v=self.i.library();self.assertEqual(v['sections']['saved'][0]['legacy_id'],4);self.assertTrue(v['legacy'][0]['linked_version_matches']);self.i.service.owner_archive(new_id(),r['route_id'],1,True);self.assertEqual(len(self.i.library()['sections']['archive']),1);self.assertEqual(self.n.idx['routes'][0]['id'],4);expect(self,'archived_route',self.i.capture,4,'tabletA')
    def test_promote_review_only_on_explicit_save(self):
        self.n.save(5,100,saved=False);r=self.i.capture(5);self.assertEqual(len(self.i.library()['sections']['review']),1);self.n.save(5,101,saved=True);x=self.i.capture(5);self.assertEqual(r['route_id'],x['route_id']);self.assertEqual(len(self.i.library()['sections']['review']),0)
    def test_legacy_protection(self):
        self.n.save(5,100,saved=False);self.assertFalse(protected_legacy(self.n,5));self.assertTrue(protected_legacy(self.n,4));self.assertTrue(protected_legacy(self.n,99));self.n.state['current_history']=[{'rid':5,'t':1}];self.assertTrue(protected_legacy(self.n,5));self.n.state['current_history']=[];self.n.state['przesylki']={'tabletA':{'rid':5,'stan':'czeka'}};self.assertTrue(protected_legacy(self.n,5))
    def test_restore_with_exact_artifact_and_binding(self):
        x=self.i.capture(4,'tabletA');self.i.close();rest=self.root/'restored';rest.mkdir();shutil.copytree(self.root/'apex-route-v2',rest/'apex-route-v2');settings(rest,owner_secret_sha256=sha(self.secret.encode()));self.i=Integration(self.n,rest,lambda r:r['blob']);self.assertEqual(self.i.bound('tabletA'),self.a['device_id']);self.assertEqual(self.call('GET','v2/delivery/'+x['delivery']['delivery_id']+'/blob')[1],self.blob)
    def test_revoke_keeps_binding_no_legacy_fallback(self):
        self.i.service.owner_revoke(self.a['device_id']);self.assertEqual(self.i.bound('tabletA'),self.a['device_id']);expect(self,'unknown_device',self.i.capture,4,'tabletA');self.assertEqual(self.call('GET','ping')[0],401)
    def test_disabled_existing_store_keeps_binding(self):
        self.i.close();settings(self.root);p=self.root/'apex-route-v2.json';p.write_bytes(b'{"enabled":false}');self.i=Integration(self.n,self.root,lambda r:r['blob']);self.assertFalse(self.i.enabled);self.assertEqual(self.i.bound('tabletA'),self.a['device_id']);expect(self,'v2_unavailable',self.i.capture,4,'tabletA')
    def test_proxy_proof_requires_exact_peer_and_secret(self):
        proof=secrets.token_urlsafe(32);cfg={'proxy_ip':'127.0.0.1','proxy_proof_sha256':sha(proof.encode())};h=Message();h['X-Forwarded-Proto']='https';fake=SimpleNamespace(connection=None,client_address=('127.0.0.1',1),headers=h);self.assertFalse(secure_transport(fake,cfg));h['X-Apex-Proxy-Proof']=proof;self.assertTrue(secure_transport(fake,cfg));fake.client_address=('127.0.0.2',1);self.assertFalse(secure_transport(fake,cfg));fake.client_address=('127.0.0.1',1);h['X-Apex-Proxy-Proof']=proof;self.assertFalse(secure_transport(fake,cfg))

# Genuine TLS server and verified client trust (not secure=True injected into the adapter).
@unittest.skipUnless(shutil.which('openssl'),'openssl unavailable')
class RealTLS(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.n=FakeNav(self.root);self.owner=secrets.token_urlsafe(32);settings(self.root,owner_secret_sha256=sha(self.owner.encode()));self.i=Integration(self.n,self.root,lambda x:x['blob']);self.dev=self.i.issue('tabletA');self.n.save(4,100);i=self.i
        class H(http.server.BaseHTTPRequestHandler):
            protocol_version='HTTP/1.1'
            def log_message(self,*a):pass
            def send(self,status,body,ctype='application/json',extra=None):
                b=body if isinstance(body,bytes) else canonical(body);self.send_response(status);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(b)));self.send_header('Cache-Control','no-store');
                if self.close_connection:self.send_header('Connection','close')
                for k,v in (extra or {}).items():self.send_header(k,v)
                self.end_headers();self.wfile.write(b)
            def dispatch(self):
                if i.device_http(self,self.command,self.path,{},lambda h,p,q,p1_device=None:h.send(200,{'ok':True,'legacy':'present','device':p1_device,'q':q}) or True,lambda h,q:h.headers.get('X-Klucz')=='synthetic-legacy'):return
                if i.owner_request(self,self.command,self.path):return
                self.send(404,{'ok':False})
            do_GET=do_POST=do_PUT=dispatch
        conf=self.root/'tls.cnf';conf.write_text('[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=ext\n[dn]\nCN=localhost\n[ext]\nsubjectAltName=DNS:localhost\n')
        cert=self.root/'cert.pem';key=self.root/'key.pem';subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1','-config',str(conf),'-keyout',str(key),'-out',str(cert)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        self.context=ssl.create_default_context(cafile=str(cert));self.servers=[]
        for tls in (False,True):
            server=http.server.ThreadingHTTPServer(('127.0.0.1',0),H);server.daemon_threads=True
            if tls:
                ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(cert,key);server.socket=ctx.wrap_socket(server.socket,server_side=True)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();self.servers.append((server,thread))
    def tearDown(self):
        for s,t in self.servers:s.shutdown();s.server_close();t.join()
        self.i.close();self.tmp.cleanup()
    def req(self,method,path,body=None,tls=True,headers=None):
        port=self.servers[int(tls)][0].server_port;c=http.client.HTTPSConnection('localhost',port,context=self.context,timeout=5) if tls else http.client.HTTPConnection('localhost',port,timeout=5);h={'Authorization':'Bearer '+self.dev['token']};h.update(headers or {})
        try:c.request(method,path,body,h);r=c.getresponse();raw=r.read();return r.status,json.loads(raw) if r.getheader('Content-Type')=='application/json' else raw
        finally:c.close()
    def test_https_capability_and_downgrade(self):
        self.assertEqual(self.req('GET','/api/nav/ping')[0],200);self.assertEqual(self.req('GET','/api/nav/ping',tls=False,headers={'X-Forwarded-Proto':'https'})[0],403)
    def test_dual_auth_preserves_legacy_fields(self):
        self.assertNotIn('legacy',self.req('GET','/api/nav/ping')[1]);r=self.req('GET','/api/nav/ping',headers={'X-Klucz':'synthetic-legacy'});self.assertEqual(r[1]['legacy'],'present');self.assertEqual(r[1]['q']['dev'],'tabletA')
    def test_owner_requires_distinct_secret(self):
        self.assertEqual(self.req('GET','/api/nav/p1/library')[0],403);self.assertEqual(self.req('GET','/api/nav/p1/library',headers={'X-Apex-Owner':self.owner})[0],200)
    def test_actual_tls_upload_and_event(self):
        a=inspect_ntr(A);h={'Content-Type':'application/octet-stream','X-Request-Id':new_id(),'X-Result-Id':new_id(),'X-Route-Source':'local','X-Geometry-Sha256':a['geometry_sha256'],'X-Axis-Sha256':a['axis_sha256']};p='/api/nav/v2/route/'+a['blob_sha256'];status,r=self.req('PUT',p,A,headers=h);self.assertEqual(status,200);self.assertTrue(self.req('PUT',p,A,headers=h)[1]['duplicate']);j=dict(request_id=new_id(),session_id=new_id(),session_generation=1,seq=1,kind='start',route_id=r['route_id'],revision=r['revision'],blob_sha256=r['blob_sha256'],result_id=h['X-Result-Id'],source='local',client_ts_ms=1);self.assertEqual(self.req('POST','/api/nav/v2/ride/event',canonical(j),headers={'Content-Type':'application/json'})[0],200)
