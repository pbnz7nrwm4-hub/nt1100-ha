import copy, json, math, secrets, struct, tempfile, threading, time, unittest
from pathlib import Path
import sys
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'ha'/'nt1100_jazdy' if (ROOT/'ha'/'nt1100_jazdy').is_dir() else ROOT.parent/'nt1100_jazdy'))
from route_integrity import HEADER,POINT,canonical,inspect_ntr,sha
from route_v2 import WireService,new_id,WireError
from route_v2_features import Features,VARIANTS,dist,point_grid,near_point
from route_v2_integration import Integration,config

# Actual NTR1 layout, synthetic geometry only.
def ntr(pts,wps,variant=1,legs=None):
    out=bytearray(HEADER.pack(b'NTR1',1,variant,len(wps),0,0,len(pts),0,0,0,0,0,b'R5 test'))
    cum=0
    for k,p in enumerate(pts):
        if k:cum+=max(1,round(dist(pts[k-1],p)))
        out+=POINT.pack(round(p[0]*1e6),round(p[1]*1e6),cum,k)
    for i,ix in enumerate(wps):out+=struct.pack('<IBBH32s',ix,2 if i==len(wps)-1 else 1,legs[i] if legs else 0,0,b'via')
    return bytes(out)

PTS=[(50+i*.001,19.) for i in range(50)]
BASE=ntr(PTS,[30,49]);MIX=ntr(PTS,[30,49],5,[1,3]);NOW=1765000000000

class Nav:
    def __init__(self):self.calls=[];self.traffic_calls=0;self.vehicle='moto';self.hook=lambda:None;self.output=None;self.incidents=[];self.now=NOW;self.available=True;self.current=123
    def settings(self):return {'vehicle':self.vehicle,'curvy':{'kreto':{'glowne':90}}}
    def plan(self,points,variants,avoid,name,**kw):
        self.calls.append((copy.deepcopy(points),variants,avoid,copy.deepcopy(kw)));self.hook()
        p=[(x['lat'],x['lon']) for x in points];out=[p[0],(p[0][0]+.001,p[0][1]+.005)]+p[1:];legs=kw['legs']
        return [{'bytes':self.output or ntr(out,list(range(2,len(out))),VARIANTS[variants[0]],[VARIANTS[x] for x in legs] if legs else None)}],{}
    def has_traffic(self):return self.available
    def incidents_along(self,*args):self.traffic_calls+=1;self.hook();return {'t':self.now//1000,'incidents':copy.deepcopy(self.incidents)}

class R5(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.n=Nav();self.w=WireService(self.root/'ledger');self.dev,self.token=self.w.owner_issue();self.dev2,self.token2=self.w.owner_issue();self.now=NOW;self.mono=1000
        self.f=Features(self.w,self.n,lambda r:r['bytes'],self.root,clock=lambda:self.now,monotonic=lambda:self.mono);self.w.features=self.f
        self.r=self.register(BASE);self.ev=self.event(self.r);self.assertEqual(self.call('POST','ride/event',self.ev)[0],200)
    def tearDown(self):self.w.close();self.tmp.cleanup()
    def call(self,method,path,body=None,token=None,headers=None):
        h={'Authorization':'Bearer '+(token or self.token),'Content-Type':'application/json'};h.update(headers or {});return self.w.handle(method,'/api/nav/v2/'+path,h,body if isinstance(body,bytes) else canonical(body) if body is not None else b'',secure=True)
    def register(self,b,token=None):
        i=inspect_ntr(b);st,r,_=self.call('PUT','route/'+i['blob_sha256'],b,token,{'Content-Type':'application/octet-stream','X-Request-Id':new_id(),'X-Result-Id':new_id(),'X-Route-Source':'local','X-Geometry-Sha256':i['geometry_sha256'],'X-Axis-Sha256':i['axis_sha256']});self.assertEqual(st,200,r);return r
    def event(self,r,**kw):
        j={k:r[k] for k in ('route_id','revision','blob_sha256')};j.update(request_id=new_id(),session_id=new_id(),session_generation=1,seq=1,kind='start',result_id=new_id(),source='local',client_ts_ms=NOW);j.update(kw);return j
    def state(self):return self.call('GET','ride/state')[1]
    def base(self):
        s=self.state();return dict(session_id=s['active_session_id'],state_version=s['state_version'],route_id=s['route_id'],revision=s['revision'],blob_sha256=s['blob_sha256'],position={'lat':50.,'lon':19.,'sample_ts_ms':self.now,'accuracy_m':5,'source':'device_gnss'},progress_index=0)
    def candidate(self,**kw):
        j=dict(self.base(),request_id=new_id(),operation='detour',next_waypoint=0,context={'vehicle':'moto','variant':'szybko','avoid':['platne'],'levels':{'platne':5},'skip':[],'blocks':[],'leg_profiles':[]},avoid_km=1);j.update(kw);return j
    def check_error(self,path,j,code,status=None):
        x=self.call('POST',path,j);self.assertEqual(x[1].get('code'),code,x);self.assertEqual(x[0],status) if status else None
    def change(self,blob=MIX):
        r=self.register(blob);e=self.event(r,session_id=self.ev['session_id'],seq=2,kind='route_changed',client_ts_ms=NOW+2000);self.assertEqual(self.call('POST','ride/event',e)[0],200);return r,e
    def test_detour_immutable_and_dedup(self):
        j=self.candidate();before=self.state();st,r,_=self.call('POST','route/candidate',j);self.assertEqual(st,200,r);c=r['candidate'];self.assertTrue(c['manual_only']);self.assertEqual(self.state(),before);self.assertEqual(self.n.current,123);self.assertEqual(self.w.ledger.read_blob(self.r['route_id'],1),BASE);self.assertEqual(self.n.calls[0][2],['platne']);self.assertEqual(self.n.calls[0][3]['levels'],{'platne':5});self.assertEqual(len(self.n.calls[0][0]),3);self.assertTrue(self.n.calls[0][3]['avoid_segment']);self.assertEqual(self.call('POST','route/candidate',j)[1]['candidate'],c);self.assertEqual(len(self.n.calls),1);self.assertEqual(self.call('GET','route/candidate/'+c['route_id']+'/blob')[0],200);self.assertEqual(self.call('GET','route/candidate/'+c['route_id']+'/blob',token=self.token2)[0],404)
        status,blob,h=self.call('GET','route/candidate/'+c['route_id']+'/blob');self.assertEqual(sha(blob),c['blob_sha256']);self.assertEqual(h['X-Axis-Sha256'],c['axis_sha256']);e=self.event(c,session_id=self.ev['session_id'],seq=2,kind='route_changed');self.assertEqual(self.call('POST','ride/event',e)[0],200);self.assertEqual(self.state()['route_id'],c['route_id'])
    def test_request_id_conflict(self):
        j=self.candidate();self.assertEqual(self.call('POST','route/candidate',j)[0],200);j['avoid_km']=2;self.check_error('route/candidate',j,'idempotency_conflict',409)
    def test_stale_after_plan(self):
        self.n.hook=lambda:self.change();self.check_error('route/candidate',self.candidate(),'state_changed',409);self.assertEqual(self.w._load().get('wire_candidates',{}),{})
    def test_lock_not_held_during_planning(self):
        got=[]
        def hook():
            t=threading.Thread(target=lambda:got.append(self.state()));t.start();t.join(2);self.assertFalse(t.is_alive())
        self.n.hook=hook;self.assertEqual(self.call('POST','route/candidate',self.candidate())[0],200);self.assertEqual(len(got),1)
    def test_revocation_during_plan(self):
        self.n.hook=lambda:self.w.owner_revoke(self.dev);self.check_error('route/candidate',self.candidate(),'unauthorized',401)
    def test_stale_position(self):
        j=self.candidate();j['position']['sample_ts_ms']-=16000;self.check_error('route/candidate',j,'position_stale',409);self.assertFalse(self.n.calls)
    def test_estimated_position(self):
        j=self.candidate();j['position']['source']='estimated';self.check_error('route/candidate',j,'position_unconfirmed',409)
    def test_wrong_progress_and_wrong_waypoint(self):
        self.check_error('route/candidate',self.candidate(progress_index=30),'progress_mismatch',409);self.check_error('route/candidate',self.candidate(next_waypoint=1),'waypoint_progress_mismatch',409)
    def test_detour_conflict(self):self.check_error('route/candidate',self.candidate(avoid_km=10),'detour_conflicts_with_waypoint',409)
    def test_missing_context(self):
        j=self.candidate();j['context'].pop('blocks');self.check_error('route/candidate',j,'routing_context_required',409)
    def test_profile_mismatch(self):
        j=self.candidate();j['context']['variant']='kreto';self.check_error('route/candidate',j,'profile_mismatch',409)
    def test_mix_preserved(self):
        self.change();j=self.candidate();j['context'].update(variant='mix',leg_profiles=['szybko','kreto']);st,r,_=self.call('POST','route/candidate',j);self.assertEqual(st,200,r);self.assertEqual(self.n.calls[-1][3]['legs'],['szybko','kreto']);self.assertEqual(self.n.calls[-1][1],['mix'])
    def test_mix_wrong_profile(self):
        self.change();j=self.candidate();j['context'].update(variant='mix',leg_profiles=['kreto','szybko']);self.check_error('route/candidate',j,'leg_profiles_mismatch',409)
    def test_alternative_explicit_profile(self):
        j=self.candidate(operation='alternative',target_variant='kreto');j.pop('avoid_km');st,r,_=self.call('POST','route/candidate',j);self.assertEqual(st,200,r);self.assertEqual(self.n.calls[-1][1],['kreto'])
    def test_same_profile_alternative_only_two_points(self):
        j=self.candidate(operation='alternative');j.pop('avoid_km');self.check_error('route/candidate',j,'alternative_not_supported',409);j['request_id']=new_id();j['next_waypoint']=1;j['progress_index']=31;j['position']['lat']=PTS[31][0];st,r,_=self.call('POST','route/candidate',j);self.assertEqual(st,200,r);self.assertEqual(self.n.calls[-1][3]['alt_index'],1)
    def test_invalid_candidate_rejected(self):
        self.n.output=ntr([PTS[0],(52.,20.)],[1]);self.check_error('route/candidate',self.candidate(),'candidate_profile_or_waypoints_mismatch',502)
    def test_settings_change_rejected(self):
        self.n.hook=lambda:setattr(self.n,'vehicle','auto');self.check_error('route/candidate',self.candidate(),'planner_settings_changed',409)
    def test_other_device_cannot_plan(self):self.assertEqual(self.call('POST','route/candidate',self.candidate(),token=self.token2)[0],409)
    def test_traffic_disabled_no_provider_calls(self):
        self.assertEqual(self.call('POST','traffic/advisory',self.base())[1]['status'],'disabled');self.assertEqual(self.n.traffic_calls,0)
    def test_traffic_advisory_and_cache(self):
        self.f.traffic_enabled=True;self.n.incidents=[{'idx':4,'delay_s':90,'closed':False},{'idx':5,'delay_s':0,'closed':True}];a=self.call('POST','traffic/advisory',self.base());self.assertEqual(a[0],200,a);self.assertEqual(a[1]['status'],'incidents_reported');self.assertEqual(len(a[1]['incidents']),2);self.assertFalse(a[1]['automatic_allowed']);self.assertEqual(self.call('POST','traffic/advisory',self.base())[1],a[1]);self.assertEqual(self.n.traffic_calls,1)
    def test_traffic_empty_unknown_and_budget(self):
        self.f.traffic_enabled=True;self.assertEqual(self.call('POST','traffic/advisory',self.base())[1]['status'],'unknown_empty');j=self.base();j['progress_index']=1;j['position']['lat']=PTS[1][0];self.assertEqual(self.call('POST','traffic/advisory',j)[1]['status'],'rate_limited');self.assertEqual(self.n.traffic_calls,1)
    def test_traffic_stale_result(self):
        self.f.traffic_enabled=True;self.n.now-=200000;self.assertEqual(self.call('POST','traffic/advisory',self.base())[1]['status'],'unavailable')
    def test_traffic_state_changed(self):
        self.f.traffic_enabled=True;self.n.hook=lambda:self.change();self.check_error('traffic/advisory',self.base(),'state_changed',409)
    def track(self,offset=0):
        # Align client timestamps with an independent recorded track using explicit owner offset.
        from datetime import datetime,timezone
        start=datetime.fromtimestamp((NOW+offset)/1000,timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ');(self.root/'0001.json').write_text(json.dumps({'start':start}));(self.root/'0001.trk').write_text('\n'.join(f'{p[0]},{p[1]},0,0,0,{i}' for i,p in enumerate(PTS[:5]))+'\n')
    def close_session(self,changed=True):
        if changed:r,e=self.change(ntr([(51+i*.001,20.) for i in range(50)],[30,49]));seq=3
        else:r=self.r;e=self.ev;seq=2
        end=self.event(r,session_id=self.ev['session_id'],seq=seq,kind='end',client_ts_ms=NOW+4000);self.assertEqual(self.call('POST','ride/event',end)[0],200);return r
    def link(self,offset=0):return dict(request_id=new_id(),device_id=self.dev,session_id=self.ev['session_id'],ride_number=1,clock_offset_ms=offset)
    def test_track_history_two_revisions(self):
        second=self.close_session();self.track(1000);j=self.link(1000);a=self.f.link(j)['link'];self.assertEqual([x['samples'] for x in a['segments']],[2,3]);self.assertEqual([x['percent'] for x in a['segments']],[100.,0.]);self.assertEqual(a['segments'][1]['route_id'],second['route_id']);self.assertEqual(a['association'],'owner_confirmed');self.assertTrue(self.f.link(j)['duplicate']);self.assertEqual(self.f.linked(j)['link'],a)
    def test_track_modified_detected(self):
        self.close_session(False);self.track();j=self.link();self.f.link(j);p=self.root/'0001.trk';p.write_text(p.read_text().replace('50.0,19.0','50.0001,19.0'))
        with self.assertRaises(WireError) as e:self.f.linked(j)
        self.assertEqual(e.exception.code,'track_changed')
    def test_track_active_not_linked(self):
        self.track();
        with self.assertRaises(WireError) as e:self.f.link(self.link())
        self.assertEqual(e.exception.code,'closed_session_required')
    def test_track_time_no_coverage(self):
        self.close_session(False);self.track(10000)
        with self.assertRaises(WireError) as e:self.f.link(self.link())
        self.assertEqual(e.exception.code,'track_session_no_coverage')
    def test_track_no_coarse_fallback(self):
        self.close_session(False);self.track();(self.root/'0001.trk').rename(self.root/'0001.thm')
        with self.assertRaises(WireError) as e:self.f.link(self.link())
        self.assertEqual(e.exception.code,'track_unavailable')
    def test_track_no_automatic_reassociation(self):
        self.close_session(False);self.track();j=self.link();self.f.link(j);j['request_id']=new_id()
        with self.assertRaises(WireError) as e:self.f.link(j)
        self.assertEqual(e.exception.code,'session_already_linked')
    def test_track_ambiguous_time(self):
        self.change();r=self.state();e=self.event(r,session_id=self.ev['session_id'],seq=3,kind='end',client_ts_ms=NOW+1000);self.assertEqual(self.call('POST','ride/event',e)[0],200);self.track()
        with self.assertRaises(WireError) as err:self.f.link(self.link())
        self.assertEqual(err.exception.code,'event_time_ambiguous')
    def test_candidate_persisted_after_restart(self):
        j=self.candidate();c=self.call('POST','route/candidate',j)[1]['candidate'];self.w.close();self.w=WireService(self.root/'ledger');self.f=Features(self.w,self.n,lambda r:r['bytes'],self.root,clock=lambda:self.now);self.w.features=self.f;self.assertEqual(self.call('POST','route/candidate',j)[1]['candidate'],c);self.assertEqual(self.call('GET','route/candidate/'+c['route_id']+'/blob')[0],200)
    def test_features_not_advertised_when_disabled(self):
        self.w.features=None;self.assertNotIn('route_candidate_v1',self.w.capabilities());self.assertEqual(self.call('POST','route/candidate',self.candidate())[0],404)
    def test_point_grid_near_pole_and_wrap(self):
        self.assertTrue(near_point(point_grid([(89.999,179.999)]),(89.999,-179.999),[100]));self.assertFalse(near_point(point_grid([(50,19)]),(50.002,19),[100]))


# Real HTTPS adapter (the planner itself is synthetic in this suite).
class R5Http(unittest.TestCase):
    def setUp(self):
        import http.server,ssl,subprocess,shutil
        from test_integration import FakeNav,settings
        from route_v2_integration import Integration
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.n=FakeNav(self.root);self.planner=Nav()
        for k in ('settings','plan','has_traffic','incidents_along'):setattr(self.n,k,getattr(self.planner,k))
        self.secret=secrets.token_urlsafe(32);settings(self.root,owner_secret_sha256=sha(self.secret.encode()),r5_enabled=True)
        self.i=Integration(self.n,self.root,lambda x:x['bytes'],track_root=self.root);self.a=self.i.issue('tabletA');self.b=self.i.issue('tabletB');self.i.service.features.clock=lambda:NOW
        i=self.i
        class H(http.server.BaseHTTPRequestHandler):
            protocol_version='HTTP/1.1'
            def log_message(self,*a):pass
            def send(self,status,body,ctype='application/json',extra=None):
                b=body if isinstance(body,bytes) else canonical(body);self.send_response(status);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(b)));self.send_header('Cache-Control','no-store')
                if self.close_connection:self.send_header('Connection','close')
                for k,v in (extra or {}).items():self.send_header(k,v)
                self.end_headers();self.wfile.write(b)
            def dispatch(self):
                if i.device_http(self,self.command,self.path,{}):return
                if i.owner_request(self,self.command,self.path):return
                self.send(404,{'ok':False,'code':'not_found'})
            do_GET=do_POST=do_PUT=dispatch
        self.conf=self.root/'tls.cnf';self.conf.write_text('[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=ext\n[dn]\nCN=localhost\n[ext]\nsubjectAltName=DNS:localhost\n')
        self.cert=self.root/'cert.pem';key=self.root/'key.pem'
        self.assertIsNotNone(shutil.which('openssl'),'TLS tests require openssl');subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1','-config',str(self.conf),'-keyout',str(key),'-out',str(self.cert)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        self.trust=ssl.create_default_context(cafile=str(self.cert));ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(self.cert,key)
        self.server=http.server.ThreadingHTTPServer(('127.0.0.1',0),H);self.server.daemon_threads=True;self.server.socket=ctx.wrap_socket(self.server.socket,server_side=True)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
    def tearDown(self):self.server.shutdown();self.server.server_close();self.thread.join();self.i.close();self.tmp.cleanup()
    def req(self,method,path,body=None,token=None,headers=None):
        import http.client
        c=http.client.HTTPSConnection('localhost',self.server.server_port,context=self.trust,timeout=10);h={'Authorization':'Bearer '+(token if token is not None else self.a['token']),'Content-Type':'application/json'};h.update(headers or {})
        try:
            c.request(method,'/api/nav/'+path,body if isinstance(body,bytes) else canonical(body) if body is not None else None,h);r=c.getresponse();b=r.read();return r.status,json.loads(b) if r.getheader('Content-Type','').startswith('application/json') else b
        finally:c.close()
    def test_https_candidate_then_owner_link(self):
        from datetime import datetime,timezone
        i=inspect_ntr(BASE);h={'Content-Type':'application/octet-stream','X-Request-Id':new_id(),'X-Result-Id':new_id(),'X-Route-Source':'local','X-Geometry-Sha256':i['geometry_sha256'],'X-Axis-Sha256':i['axis_sha256']}
        self.assertIn('route_candidate_v1',self.req('GET','ping')[1]['capabilities']);self.assertNotIn('traffic_advisory_v1',self.req('GET','ping')[1]['capabilities']);st,r=self.req('PUT','v2/route/'+i['blob_sha256'],BASE,headers=h);self.assertEqual(st,200,r)
        ev={k:r[k] for k in ('route_id','revision','blob_sha256')};ev.update(request_id=new_id(),session_id=new_id(),session_generation=1,seq=1,kind='start',result_id=new_id(),source='local',client_ts_ms=NOW);self.assertEqual(self.req('POST','v2/ride/event',ev)[0],200)
        s=self.req('GET','v2/ride/state')[1];j={k:s[k] for k in ('route_id','revision','blob_sha256','state_version')};j.update(session_id=ev['session_id'],position={'lat':50.,'lon':19.,'sample_ts_ms':NOW,'accuracy_m':5,'source':'device_gnss'},progress_index=0,request_id=new_id(),operation='detour',next_waypoint=0,context={'vehicle':'moto','variant':'szybko','avoid':[],'levels':{},'skip':[],'blocks':[],'leg_profiles':[]},avoid_km=1)
        st,c=self.req('POST','v2/route/candidate',j);self.assertEqual(st,200,c);c=c['candidate'];st,b=self.req('GET','v2/route/candidate/'+c['route_id']+'/blob');self.assertEqual((st,sha(b)),(200,c['blob_sha256']));self.assertEqual(self.req('GET','v2/route/candidate/'+c['route_id']+'/blob',token=self.b['token'])[0],404)
        self.assertEqual(self.req('GET','v2/ride/state')[1],s)
        end=dict(ev,request_id=new_id(),seq=2,kind='end',client_ts_ms=NOW+4000);self.assertEqual(self.req('POST','v2/ride/event',end)[0],200)
        (self.root/'0001.json').write_text(json.dumps({'start':datetime.fromtimestamp(NOW/1000,timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}));(self.root/'0001.trk').write_text('\n'.join(f'{p[0]},{p[1]},0,0,0,{i}' for i,p in enumerate(PTS[:5])))
        link=dict(request_id=new_id(),device_id=self.a['device_id'],session_id=ev['session_id'],ride_number=1,clock_offset_ms=0)
        self.assertEqual(self.req('POST','p1/track/link',link)[0],403);st,l=self.req('POST','p1/track/link',link,headers={'X-Apex-Owner':self.secret});self.assertEqual(st,200,l);self.assertEqual(l['link']['segments'][0]['percent'],100.)
        self.assertEqual(self.req('POST','p1/track/report',{'device_id':self.a['device_id'],'session_id':ev['session_id']},headers={'X-Apex-Owner':self.secret})[1]['link'],l['link']);self.assertEqual(self.req('GET','p1/library',headers={'X-Apex-Owner':self.secret})[1]['track_links'][0]['ride_number'],1)
    def test_config_traffic_requires_explicit_feature(self):
        from test_integration import settings
        settings(self.root,r5_traffic_enabled=True)
        with self.assertRaises(ValueError):config(self.root)
        settings(self.root,r5_enabled=True,r5_traffic_enabled=True);self.assertTrue(config(self.root)['r5_traffic_enabled'])

if __name__=='__main__':unittest.main()
