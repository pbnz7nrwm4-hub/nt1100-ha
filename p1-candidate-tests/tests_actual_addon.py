"""Run ONLY in the patched isolated HA checkout. Actual Ingest, Page, Nav and pack_ntr.
No external network or HA supervisor; all storage is synthetic in a temporary directory.
This suite is not counted in the package-only test results.
"""
from pathlib import Path
import copy, http.client, http.server, json, os, secrets, shutil, ssl, subprocess, sys, tempfile, threading, time, unittest, urllib.request, urllib.parse, urllib.error
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
ADDON=ROOT/'nt1100_jazdy'
if not (ADDON/'server.py').is_file():raise SystemExit('Run from prepared isolated checkout only')
TMP=tempfile.TemporaryDirectory(prefix='p1-real-addon-');P=Path(TMP.name)
os.environ.update(NT_SHARE=str(P/'share'),NT_DATA=str(P/'data'),NT_INGRESS_PEERS='127.0.0.1',NT_INGRESS_PORT='0',NT_INGEST_PORT='0',NT_WEATHER='0',SUPERVISOR_TOKEN='',NT_FIRMWARE=str(P/'fw'),NT_WWW=str(ADDON/'www'))
for d in ('share','data','fw'):(P/d).mkdir()
sys.path.insert(0,str(ADDON))
import server as srv
import nav, navapi
from route_v2_integration import Integration
from route_integrity import canonical,sha,inspect_ntr
from route_v2 import new_id
OLD_OPEN=urllib.request.urlopen

def local_only(req,*a,**kw):
    url=req.full_url if isinstance(req,urllib.request.Request) else str(req)
    if urllib.parse.urlsplit(url).hostname not in ('127.0.0.1','localhost','::1'):raise urllib.error.URLError('external network disabled in P1 test')
    return OLD_OPEN(req,*a,**kw)

class EndToEnd(unittest.TestCase):
    def test_real_addon_routes_and_restore(self):
        owner=secrets.token_urlsafe(32);cfg=P/'data/apex-route-v2.json';cfg.write_bytes(canonical({'enabled':True,'owner_secret_sha256':sha(owner.encode())}));cfg.chmod(0o600)
        n=nav.Nav(srv.SHARE,srv.DATA,lambda:{},srv.log);i=Integration(n,srv.DATA,nav.pack_ntr,srv.log)
        navapi.SRV=srv;navapi.NAV=n;navapi.P1=i;navapi.PREVIEW_IDS.clear();navapi.PLANS.clear()
        screen=srv.screen_key();auth={'X-Klucz':screen};owner_h={'X-Apex-Owner':owner}
        conf=P/'tls.cnf';conf.write_text('[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=ext\n[dn]\nCN=localhost\n[ext]\nsubjectAltName=DNS:localhost\n')
        cert=P/'cert.pem';key=P/'key.pem';subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1','-config',str(conf),'-keyout',str(key),'-out',str(cert)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(cert,key);trust=ssl.create_default_context(cafile=str(cert));servers=[]
        for handler,tls in ((srv.Ingest,True),(srv.Page,False),(srv.Ingest,False)):
            h=http.server.ThreadingHTTPServer(('127.0.0.1',0),handler);h.daemon_threads=True
            if tls:h.socket=ctx.wrap_socket(h.socket,server_side=True)
            t=threading.Thread(target=h.serve_forever,daemon=True);t.start();servers.append((h,t,tls))
        def req(which,method,path,body=None,headers=None):
            h,t,tls=servers[which];c=http.client.HTTPSConnection('localhost',h.server_port,context=trust,timeout=10) if tls else http.client.HTTPConnection('localhost',h.server_port,timeout=10)
            hdr=dict(headers or {})
            if isinstance(body,dict):body=canonical(body);hdr['Content-Type']='application/json'
            try:
                c.request(method,path,body,hdr);r=c.getresponse();b=r.read();return r.status,json.loads(b) if r.getheader('Content-Type','').startswith('application/json') else b
            finally:c.close()
        try:
            with patch('urllib.request.urlopen',local_only):
                for dev in ('tabletA','tabletB','oldscreen'):
                    st,j=req(0,'GET','/api/nav/ping?k=ekran5&dev='+dev,headers=auth);self.assertEqual(st,200,j);self.assertNotIn('capabilities',j)
                self.assertEqual(req(1,'POST','/api/nav/p1/device/issue',{'legacy_device':'tabletA'})[0],403)
                st,a=req(1,'POST','/api/nav/p1/device/issue',{'legacy_device':'tabletA'},owner_h);self.assertEqual(st,200,a)
                st,b=req(1,'POST','/api/nav/p1/device/issue',{'legacy_device':'tabletB'},owner_h);self.assertEqual(st,200,b)
                ah={'Authorization':'Bearer '+a['token']};bh={'Authorization':'Bearer '+b['token']}
                st,j=req(0,'GET','/api/nav/ping?k=ekran5&dev=spoofed',headers=dict(ah,**auth));self.assertEqual(st,200,j);self.assertIn('delivery_revision_v1',j['capabilities']);self.assertIn('routes',j);self.assertNotIn('spoofed',n.state['urzadzenia']);self.assertIsNone(j['przesylka'])
                self.assertEqual(req(2,'GET','/api/nav/ping',headers=dict(ah,**{'X-Forwarded-Proto':'https'}))[0],403)
                self.assertNotIn('routes',req(0,'GET','/api/nav/ping',headers=ah)[1]);self.assertEqual(req(0,'GET','/api/nav/p1/library',headers=owner_h)[0],401)
                # Actual serializer and planner save; route calculation is a deterministic fixture, not a live router.
                r=n.build_route([(50.,19.),(50.001,19.001),(50.002,19.002)],'P1 synthetic','gpx',variant='szybko',with_weather=False)
                plan='p1-synthetic-plan';navapi.PLANS[plan]=(time.time(),[copy.deepcopy(r)])
                st,saved=req(1,'POST','/api/nav/send',{'token':plan,'variant':'szybko','to':'tabletA'});self.assertEqual(st,200,saved);rid=saved['id'];self.assertIsNone(n.index()['current']);blob=Path(n.route_path(rid,'ntr')).read_bytes()
                d=req(0,'GET','/api/nav/v2/delivery',headers=ah)[1]['delivery'];self.assertEqual(req(0,'GET','/api/nav/v2/delivery/'+d['delivery_id']+'/blob',headers=ah),(200,blob));self.assertEqual(req(0,'GET','/api/nav/v2/delivery/'+d['delivery_id']+'/blob',headers=bh)[0],404)
                self.assertEqual(req(1,'POST','/api/nav/current',{'id':rid,'to':'tabletB'})[0],200)
                d2=req(0,'GET','/api/nav/v2/delivery',headers=bh)[1]['delivery'];self.assertEqual(d2['route_id'],d['route_id']);self.assertNotEqual(d2['delivery_id'],d['delivery_id'])
                j={k:d[k] for k in ('delivery_id','route_id','revision','blob_sha256','geometry_sha256')};j.update(request_id=new_id(),state='APPLIED',failure=None,result_id=new_id(),client_ts_ms=1)
                self.assertEqual(req(0,'POST','/api/nav/v2/delivery/ack',j,ah)[0],200);self.assertTrue(req(0,'POST','/api/nav/v2/delivery/ack',j,ah)[1]['duplicate'])
                ev=dict(request_id=new_id(),session_id=new_id(),session_generation=1,seq=1,kind='start',route_id=d['route_id'],revision=d['revision'],blob_sha256=d['blob_sha256'],result_id=j['result_id'],source='ha',client_ts_ms=1)
                self.assertEqual(req(0,'POST','/api/nav/v2/ride/event',ev,ah)[0],200)
                before=copy.deepcopy(n.state);self.assertEqual(req(0,'POST','/api/nav/jazda',{'dev':'tabletA','stan':'koniec'},auth)[0],409);self.assertEqual(n.state,before);self.assertEqual(req(0,'GET','/api/nav/v2/ride/state',headers=ah)[1]['active_session_id'],ev['session_id'])
                # Existing old client remains on the existing legacy channel.
                self.assertEqual(req(1,'POST','/api/nav/current',{'id':rid,'to':'oldscreen'})[0],200)
                self.assertEqual(req(0,'GET','/api/nav/ping?dev=oldscreen',headers=auth)[1]['przesylka']['id'],rid)
                self.assertEqual(req(0,'POST','/api/nav/przesylka',{'dev':'oldscreen','id':rid,'stan':'odebrana'},auth)[0],200)
                self.assertEqual(req(0,'POST','/api/nav/jazda',{'dev':'oldscreen','id':rid,'zrodlo':'ha'},auth)[0],200)
                # A legacy edit in the same second cannot reuse a revision. The delivered v2 blob stays unchanged.
                old=n.route(rid);old_version=old['version']
                with patch('nav.time.time',return_value=old_version):n.store_route(old,False,zapisana=True,replace=True)
                self.assertEqual(n.route(rid)['version'],old_version+1)
                self.assertEqual(req(0,'GET','/api/nav/v2/delivery/'+d2['delivery_id']+'/blob',headers=bh)[1],blob)
                self.assertEqual(req(1,'GET','/p1-library')[0],200);self.assertEqual(req(1,'GET','/api/nav/p1/library')[0],403)
                st,lib=req(1,'GET','/api/nav/p1/library',headers=owner_h);self.assertEqual(st,200,lib);self.assertTrue(lib['legacy_included']);self.assertFalse(lib['deletion_allowed'])
                # Real preview cache path: 100 candidates with actual serializer; no network or new saved routes.
                count=len([x for x in n.index()['routes'] if x.get('zapisana')]);cur=n.index()['current']
                with patch.object(n,'plan',side_effect=lambda *a,**kw:([copy.deepcopy(r)],{})):
                    for _ in range(100):navapi.goto('',variant='szybko',dest={'lat':50.002,'lon':19.002,'name':'Synthetic'},start={'lat':50.,'lon':19.,'name':'Start'},preview=True)
                self.assertEqual(len([x for x in n.index()['routes'] if x.get('zapisana')]),count);self.assertEqual(n.index()['current'],cur)
                # R8.2: no automatic physical deletion. Previews beyond the visible 40 are DETACHED (marked for a future approved inventory), never removed.
                rows=n.index()['routes'];self.assertGreaterEqual(len(rows),100);self.assertGreaterEqual(sum(1 for x in rows if isinstance(x.get('library_inventory'),dict)),60);self.assertTrue(all(x.get('library_technical') is True for x in rows if isinstance(x.get('library_inventory'),dict)))
                self.assertTrue(all(Path(n.route_path(x['id'],e)).is_file() for x in rows for e in ('json','ntr')))
                # D5: legacy route history survives replacement and end even when v2 is active.
                prior_current=n.index()['current']
                st,first=req(0,'POST','/api/nav/jazda/trasa',{'dev':'oldscreen','pts':[[50.,19.],[50.002,19.002]]},auth);self.assertEqual(st,200,first)
                p1={ext:Path(n.route_path(first['id'],ext)).read_bytes() for ext in ('json','ntr')}
                st,second=req(0,'POST','/api/nav/jazda/trasa',{'dev':'oldscreen','pts':[[50.,19.],[50.003,19.003]]},auth);self.assertEqual(st,200,second);self.assertNotEqual(first['id'],second['id'])
                p2={ext:Path(n.route_path(second['id'],ext)).read_bytes() for ext in ('json','ntr')}
                self.assertEqual(navapi.jazda('oldscreen')['rid'],second['id'])
                self.assertEqual(req(0,'POST','/api/nav/jazda',{'dev':'oldscreen','stan':'koniec'},auth)[0],200)
                self.assertIsNone(navapi.jazda('oldscreen'))
                self.assertEqual(n.index()['current'],prior_current)
                for rr,pair in ((first,p1),(second,p2)):
                    self.assertIsNotNone(navapi.route_entry(rr['id']))
                    self.assertEqual({ext:Path(n.route_path(rr['id'],ext)).read_bytes() for ext in ('json','ntr')},pair)
                    self.assertTrue(any(x['rid']==rr['id'] for x in n.state['current_history']))
                self.assertEqual(req(0,'GET','/api/nav/v2/ride/state',headers=ah)[1]['active_session_id'],ev['session_id'])
                # Current and historical exact artifacts are preserved on full synthetic data restore.
                state=req(0,'GET','/api/nav/v2/ride/state',headers=ah)[1]
        finally:
            for h,t,_ in servers:h.shutdown();h.server_close();t.join()
            i.close()
        restore=P/'restore';restore.mkdir();shutil.copytree(P/'share',restore/'share');shutil.copytree(P/'data',restore/'data')
        n2=nav.Nav(str(restore/'share'),str(restore/'data'),lambda:{},srv.log);i2=Integration(n2,str(restore/'data'),nav.pack_ntr,srv.log)
        try:
            self.assertEqual(i2.service.handle('GET','/api/nav/v2/ride/state',ah,secure=True)[1],state);self.assertEqual(i2.service.ledger.read_blob(d['route_id'],d['revision']),blob);self.assertEqual(n2.index(),n.index())
        finally:i2.close();navapi.P1=None

if __name__=='__main__':
    try:
        result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(EndToEnd))
    finally:TMP.cleanup()
    raise SystemExit(0 if result.wasSuccessful() else 1)
