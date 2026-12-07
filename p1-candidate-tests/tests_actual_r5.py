"""Run only on prepared R5 checkout. Real Nav.plan, pack_ntr, Ingest and Page.
GraphHopper response is a deterministic fixture, NOT a live engine acceptance test.
"""
import copy, http.client, http.server, json, os, secrets, ssl, subprocess, threading, time, unittest
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
from tests_actual_addon import TMP,P,srv,nav,navapi,local_only
from route_integrity import inspect_ntr,canonical,sha
from route_v2 import new_id

class ActualR5(unittest.TestCase):
    def test_real_addon_r5_http(self):
        owner=secrets.token_urlsafe(32);cfg=P/'data/apex-route-v2.json';cfg.write_bytes(canonical({'enabled':True,'r5_enabled':True,'owner_secret_sha256':sha(owner.encode())}));cfg.chmod(0o600)
        Path(srv.RIDES).mkdir(parents=True,exist_ok=True)
        n=navapi.init(srv);i=navapi.P1
        self.assertIsNotNone(i.service.features);self.assertEqual(i.service.features.track_root,Path(srv.RIDES))
        auth={'X-Klucz':srv.screen_key()};oh={'X-Apex-Owner':owner}
        conf=P/'r5-tls.cnf';conf.write_text('[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=ext\n[dn]\nCN=localhost\n[ext]\nsubjectAltName=DNS:localhost\n')
        cert=P/'r5-cert.pem';key=P/'r5-key.pem';subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1','-config',str(conf),'-keyout',str(key),'-out',str(cert)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(cert,key);trust=ssl.create_default_context(cafile=str(cert));servers=[]
        for handler,tls in ((srv.Ingest,True),(srv.Page,False)):
            h=http.server.ThreadingHTTPServer(('127.0.0.1',0),handler);h.daemon_threads=True
            if tls:h.socket=ctx.wrap_socket(h.socket,server_side=True)
            t=threading.Thread(target=h.serve_forever,daemon=True);t.start();servers.append((h,t,tls))
        def req(which,method,path,body=None,headers=None):
            h,t,tls=servers[which];c=http.client.HTTPSConnection('localhost',h.server_port,context=trust,timeout=15) if tls else http.client.HTTPConnection('localhost',h.server_port,timeout=15)
            hdr=dict(headers or {})
            if isinstance(body,dict):body=canonical(body);hdr['Content-Type']='application/json'
            try:
                c.request(method,path,body,hdr);r=c.getresponse();b=r.read();return r.status,json.loads(b) if r.getheader('Content-Type','').startswith('application/json') else b
            finally:c.close()
        pre='/api/nav/'
        try:
            with patch('urllib.request.urlopen',local_only):
                for dev in ('tabletA','tabletB'):
                    self.assertEqual(req(0,'GET',pre+'ping?k=ekran5&dev='+dev,headers=auth)[0],200)
                st,a=req(1,'POST',pre+'p1/device/issue',{'legacy_device':'tabletA'},oh);self.assertEqual(st,200,a)
                st,b=req(1,'POST',pre+'p1/device/issue',{'legacy_device':'tabletB'},oh);self.assertEqual(st,200,b)
                ah={'Authorization':'Bearer '+a['token']};bh={'Authorization':'Bearer '+b['token']}
                st,ping=req(0,'GET',pre+'ping?k=ekran5&dev=spoof',headers=dict(auth,**ah));self.assertEqual(st,200,ping);self.assertIn('route_candidate_v1',ping['capabilities']);self.assertNotIn('traffic_advisory_v1',ping['capabilities']);self.assertNotIn('spoof',n.state['urzadzenia'])
                # Build a real HA NTR1 with an intermediate stop, without storing it as current.
                pts=[(50+i*.001,19.) for i in range(50)]
                way=[{'lat':50.03,'lon':19.,'name':'via','kind':1},{'lat':50.049,'lon':19.,'name':'cel','kind':2}]
                base=n.build_route(pts,'R5 synthetic','silnik',waypoints=way,variant='szybko',with_weather=False)
                blob=nav.pack_ntr(base);z=inspect_ntr(blob);self.assertEqual(len(z['waypoints']),2)
                hh=dict(ah,**{'Content-Type':'application/octet-stream','X-Request-Id':new_id(),'X-Result-Id':new_id(),'X-Route-Source':'ha','X-Geometry-Sha256':z['geometry_sha256'],'X-Axis-Sha256':z['axis_sha256']})
                st,r=req(0,'PUT',pre+'v2/route/'+z['blob_sha256'],blob,hh);self.assertEqual(st,200,r)
                epoch=(int(time.time())-10)*1000
                ev={k:r[k] for k in ('route_id','revision','blob_sha256')};ev.update(request_id=new_id(),session_id=new_id(),session_generation=1,seq=1,kind='start',result_id=hh['X-Result-Id'],source='ha',client_ts_ms=epoch)
                self.assertEqual(req(0,'POST',pre+'v2/ride/event',ev,ah)[0],200)
                state=req(0,'GET',pre+'v2/ride/state',headers=ah)[1];before=copy.deepcopy(n.index());calls=[]
                # Real Nav.plan handles the response, via points, axes and packer. Only remote GH computation is stubbed.
                def gh(points,variant,avoid,*args,**kwargs):
                    calls.append((points,variant,avoid,args,kwargs));p=list(points);shape=[p[0],(p[0][0]+.001,p[0][1]+.006)]+p[1:]
                    return {'pts':shape,'times':[0,120,360,600],'instr':[],'dist_m':6200,'time_s':600,'snapped':None,'limits':[]}
                j={k:state[k] for k in ('route_id','revision','blob_sha256','state_version')};j.update(session_id=ev['session_id'],position={'lat':50.,'lon':19.,'sample_ts_ms':int(time.time()*1000),'accuracy_m':5,'source':'device_gnss'},progress_index=0,request_id=new_id(),operation='detour',next_waypoint=0,context={'vehicle':'moto','variant':'szybko','avoid':['platne'],'levels':{'platne':5},'skip':[],'blocks':[],'leg_profiles':[]},avoid_km=1)
                with patch.object(n,'gh_route',side_effect=gh):
                    st,c=req(0,'POST',pre+'v2/route/candidate',j,ah);self.assertEqual(st,200,c);self.assertTrue(req(0,'POST',pre+'v2/route/candidate',j,ah)[1]['duplicate'])
                self.assertEqual(len(calls),1);self.assertEqual(calls[0][1:3],('szybko',['platne']));c=c['candidate'];self.assertEqual(n.index(),before);self.assertEqual(req(0,'GET',pre+'v2/ride/state',headers=ah)[1],state)
                st,new=req(0,'GET',pre+'v2/route/candidate/'+c['route_id']+'/blob',headers=ah);self.assertEqual((st,sha(new)),(200,c['blob_sha256']));self.assertEqual(req(0,'GET',pre+'v2/route/candidate/'+c['route_id']+'/blob',headers=bh)[0],404)
                self.assertEqual(i.service.ledger.read_blob(r['route_id'],r['revision']),blob);self.assertEqual(len(inspect_ntr(new)['waypoints']),2)
                tele={k:j[k] for k in ('session_id','state_version','route_id','revision','blob_sha256','position','progress_index')};self.assertEqual(req(0,'POST',pre+'v2/traffic/advisory',tele,ah)[1]['status'],'disabled')
                change=dict(ev,request_id=new_id(),result_id=new_id(),seq=2,kind='route_changed',client_ts_ms=epoch+2000,**{k:c[k] for k in ('route_id','revision','blob_sha256')});self.assertEqual(req(0,'POST',pre+'v2/ride/event',change,ah)[0],200)
                self.assertEqual(req(0,'POST',pre+'v2/ride/event',dict(change,request_id=new_id(),seq=3,kind='end',client_ts_ms=epoch+4000),ah)[0],200)
                root=Path(srv.RIDES);(root/'0001.json').write_text(json.dumps({'start':datetime.fromtimestamp(epoch/1000,timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}));(root/'0001.trk').write_text('\n'.join(f'{p[0]},{p[1]},0,0,0,{k}' for k,p in enumerate(pts[:5])))
                q=dict(request_id=new_id(),device_id=a['device_id'],session_id=ev['session_id'],ride_number=1,clock_offset_ms=0)
                self.assertEqual(req(1,'POST',pre+'p1/track/link',q)[0],403);st,l=req(1,'POST',pre+'p1/track/link',q,oh);self.assertEqual(st,200,l);self.assertEqual([x['samples'] for x in l['link']['segments']],[2,3]);self.assertEqual(l['link']['segments'][1]['route_id'],c['route_id'])
                st,rep=req(1,'POST',pre+'p1/track/report',{'device_id':a['device_id'],'session_id':ev['session_id']},oh);self.assertEqual((st,rep['link']),(200,l['link']));self.assertIn(b'track-panel',req(1,'GET','/p1-library')[1]);self.assertEqual(n.index(),before)
        finally:
            for h,t,_ in servers:h.shutdown();h.server_close();t.join()
            i.close();navapi.P1=None

if __name__=='__main__':
    try:result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ActualR5))
    finally:TMP.cleanup()
    raise SystemExit(0 if result.wasSuccessful() else 1)
