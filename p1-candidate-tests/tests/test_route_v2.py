import concurrent.futures
import hashlib
import http.client
import http.server
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import unittest
import uuid
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'ha'/'nt1100_jazdy' if (ROOT/'ha'/'nt1100_jazdy').is_dir() else ROOT.parent/'nt1100_jazdy'))
import route_v2 as v
from route_integrity import inspect_ntr
from route_v2_http import try_handle
A=(ROOT/'fixtures/trasa.ntr').read_bytes();B=(ROOT/'fixtures/demo.ntr').read_bytes()

def u():return str(uuid.uuid4())
def dump(j):return json.dumps(j,separators=(',',':')).encode()

class Wire(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)/'ledger'
        self.s=v.WireService(self.root);self.d,self.t=self.s.owner_issue();self.d2,self.t2=self.s.owner_issue()
    def tearDown(self):self.s.close();self.tmp.cleanup()
    def call(self,method,path,body=None,token=None,secure=True,headers=None):
        h={'Authorization':'Bearer '+(self.t if token is None else token),'Content-Type':'application/json'}
        h.update(headers or {});return self.s.handle(method,'/api/nav/'+path,h,b'' if body is None else (body if isinstance(body,bytes) else dump(body)),secure=secure)
    def reg(self,blob=A,request=None,token=None,result=None,source='local',headers=None):
        i=inspect_ntr(blob);h={'Content-Type':'application/octet-stream','X-Request-Id':request or u(),'X-Result-Id':result or u(),'X-Route-Source':source,'X-Geometry-Sha256':i['geometry_sha256'],'X-Axis-Sha256':i['axis_sha256']};h.update(headers or {})
        return self.call('PUT','v2/route/'+i['blob_sha256'],blob,token=token,headers=h)
    def saved(self,blob=A):return self.s.owner_save(u(),blob,u())
    def deliver(self,rec=None,dev=None):
        r=rec or self.saved();return self.s.owner_enqueue(u(),dev or self.d,r['route_id'],r['revision'])['delivery']
    def ack(self,d,**kw):
        j={k:d[k] for k in ('delivery_id','route_id','revision','blob_sha256','geometry_sha256')};j.update(request_id=u(),state='APPLIED',failure=None,result_id=u(),client_ts_ms=1733500000000);j.update(kw);return j
    def event(self,r=None,**kw):
        r=r or self.reg()[1];j={k:r[k] for k in ('route_id','revision','blob_sha256')};j.update(request_id=u(),session_id=u(),session_generation=1,seq=1,kind='start',result_id=u(),source='local',client_ts_ms=1733500000000);j.update(kw);return j
    def state(self):return self.call('GET','v2/ride/state')[1]
    def reconcile(self,st=None,**kw):
        st=st or self.state();j=dict(request_id=u(),known_generation=st['device_epoch'],expected_device_epoch=st['device_epoch'],expected_active_session_id=st['active_session_id'],expected_state_version=st['state_version'],reason='counter_lost');j.update(kw);return j
    def test_auth(self):
        self.assertEqual(self.call('GET','ping')[1]['capabilities'],v.CAPABILITIES);self.assertEqual(self.call('GET','ping',token='shared')[0],401);self.assertEqual(self.call('GET','ping',secure=False)[0],403)
    def test_token_hash_not_raw(self):self.assertNotIn(self.t,self.s.ledger.path.read_text())
    def test_rotate_revoke(self):
        d,t=self.s.owner_issue(self.d,rotate=True);self.assertEqual(d,self.d);self.assertEqual(self.call('GET','ping')[0],401);self.assertEqual(self.call('GET','ping',token=t)[0],200);self.s.owner_revoke(d);self.assertEqual(self.call('GET','ping',token=t)[0],401)
    def test_register_matches_vectors(self):
        for blob in (A,B):
            status,j,_=self.reg(blob);self.assertEqual(status,200);i=inspect_ntr(blob)
            for k in ('blob_sha256','geometry_sha256','axis_sha256'):self.assertEqual(j[k],i[k])
    def test_register_no_global_state(self):
        self.reg();s=self.s._load();self.assertEqual(len(s['routes']),1);self.assertEqual(next(iter(s['routes'].values()))['category'],'technical');self.assertEqual(s['active'],{});self.assertNotIn('current',s)
    def test_duplicate_register(self):
        req,result=u(),u();x=self.reg(request=req,result=result)[1];y=self.reg(request=req,result=result)[1];z=self.reg()[1];self.assertFalse(x['duplicate']);self.assertTrue(y['duplicate']);self.assertTrue(z['duplicate']);self.assertEqual(x['route_id'],z['route_id']);self.assertEqual(self.s.ledger.usage()['revisions'],1)
    def test_register_conflict_metadata(self):
        q=u();r=u();self.reg(request=q,result=r);self.assertEqual(self.reg(request=q,result=r,source='ha')[1]['code'],'idempotency_conflict')
    def test_hash_mismatch(self):
        self.assertEqual(self.reg(headers={'X-Geometry-Sha256':'0'*64})[1]['code'],'geometry_mismatch');self.assertEqual(self.reg(headers={'X-Axis-Sha256':'0'*64})[1]['code'],'axis_mismatch')
    def test_invalid_ntr(self):
        i=inspect_ntr(A);h={'Content-Type':'application/octet-stream','X-Request-Id':u(),'X-Result-Id':u(),'X-Route-Source':'local','X-Geometry-Sha256':i['geometry_sha256'],'X-Axis-Sha256':i['axis_sha256']};self.assertEqual(self.call('PUT','v2/route/'+i['blob_sha256'],A[:-1],headers=h)[1]['code'],'bad_ntr')
    def test_cross_device_blob_dedup_without_identity_leak(self):
        x,y=self.reg()[1],self.reg(token=self.t2)[1];self.assertNotEqual(x['route_id'],y['route_id']);self.assertEqual(len(list(self.s.ledger.blobs.glob('*.ntr'))),1);self.assertEqual(self.call('POST','v2/ride/event',self.event(x),token=self.t2)[0],403)
    def test_delivery_read_no_ack(self):
        d=self.deliver();before=self.s.ledger.path.read_bytes();r=self.call('GET','v2/delivery')[1]['delivery'];self.assertEqual(r['delivery_id'],d['delivery_id']);status,body,h=self.call('GET','v2/delivery/'+d['delivery_id']+'/blob');self.assertEqual((status,body),(200,A));self.assertEqual(h['X-Blob-Sha256'],d['blob_sha256']);self.assertEqual(before,self.s.ledger.path.read_bytes())
    def test_delivery_cross_device(self):
        d=self.deliver();self.assertIsNone(self.call('GET','v2/delivery',token=self.t2)[1]['delivery']);self.assertEqual(self.call('GET','v2/delivery/'+d['delivery_id']+'/blob',token=self.t2)[0],404);self.assertEqual(self.call('POST','v2/delivery/ack',self.ack(d),token=self.t2)[0],409)
    def test_applied_ack_and_retry(self):
        j=self.ack(self.deliver());a=self.call('POST','v2/delivery/ack',j);b=self.call('POST','v2/delivery/ack',j);self.assertEqual(a[0],200);self.assertFalse(a[1]['duplicate']);self.assertTrue(b[1]['duplicate']);self.assertIsNone(self.call('GET','v2/delivery')[1]['delivery'])
    def test_applied_requires_result(self):self.assertEqual(self.call('POST','v2/delivery/ack',self.ack(self.deliver(),result_id=None))[0],400)
    def test_ack_exact_bytes(self):
        j=self.ack(self.deliver());self.call('POST','v2/delivery/ack',dump(j));self.assertEqual(self.call('POST','v2/delivery/ack',json.dumps(j,indent=2).encode())[1]['code'],'idempotency_conflict')
    def test_ack_other_states(self):
        for st in ('FAILED','CANCELLED','SUPERSEDED'):
            self.assertEqual(self.call('POST','v2/delivery/ack',self.ack(self.deliver(),state=st,failure='test'))[1]['delivery']['state'],st)
        self.assertEqual(self.call('POST','v2/delivery/ack',self.ack(self.deliver(),state='EXPIRED'))[0],400)
    def test_superseded_late_applied(self):
        a=self.deliver();b=self.deliver(self.saved(B));self.assertEqual(self.call('POST','v2/delivery/ack',self.ack(a))[1]['code'],'obsolete_delivery');self.assertEqual(self.call('GET','v2/delivery')[1]['delivery']['delivery_id'],b['delivery_id']);self.assertEqual(self.call('GET','v2/delivery/'+a['delivery_id']+'/blob')[0],410);self.assertEqual(self.call('POST','v2/ride/event',self.event(a))[0],200)
    def test_two_devices_independent(self):
        a=self.deliver();b=self.deliver(dev=self.d2);self.call('POST','v2/delivery/ack',self.ack(a));self.assertEqual(self.call('GET','v2/delivery',token=self.t2)[1]['delivery']['delivery_id'],b['delivery_id'])
    def test_event_history_revisions(self):
        a=self.event();self.assertEqual(self.call('POST','v2/ride/event',a)[0],200);r=self.reg(B)[1];b=self.event(r,session_id=a['session_id'],seq=2,kind='route_changed');self.assertEqual(self.call('POST','v2/ride/event',b)[0],200);end=dict(b,seq=3,kind='end',request_id=u());self.assertEqual(self.call('POST','v2/ride/event',end)[0],200);self.assertEqual(self.state()['active_session_id'],None);self.assertEqual(self.s.ledger.usage()['references_by_kind']['ride_history'],2)
    def test_missing_revision_or_device_claim(self):
        j=self.event();self.assertEqual(self.call('POST','v2/ride/event',dict(j,route_id=None))[0],400);self.assertEqual(self.call('POST','v2/ride/event',dict(j,device_id=self.d))[0],400)
    def test_event_order_and_end(self):
        a=self.event();self.assertEqual(self.call('POST','v2/ride/event',a)[0],200);self.assertEqual(self.call('POST','v2/ride/event',dict(a,request_id=u(),seq=3,kind='route_changed'))[1]['code'],'out_of_order');r=self.reg(B)[1];b=self.event(r,session_id=a['session_id'],seq=2,kind='end');self.assertEqual(self.call('POST','v2/ride/event',b)[1]['code'],'end_revision_mismatch');self.assertEqual(self.state()['last_seq'],1)
    def test_lost_event_response_restart(self):
        a=self.event();raw=dump(a);x=self.call('POST','v2/ride/event',raw);self.s.close();self.s=v.WireService(self.root);y=self.call('POST','v2/ride/event',raw);self.assertEqual(x[1]['event'],y[1]['event']);self.assertTrue(y[1]['duplicate']);self.assertEqual(self.state()['last_seq'],1)
    def test_session_generation(self):
        a=self.event(session_generation=2);self.assertEqual(self.call('POST','v2/ride/event',a)[1]['code'],'stale_generation');a=dict(a,session_generation=1);self.assertEqual(self.call('POST','v2/ride/event',a)[0],200);self.assertEqual(self.call('POST','v2/ride/event',self.event(session_generation=2))[1]['code'],'active_session')
    def test_reconcile_cas_and_retry(self):
        a=self.event();self.call('POST','v2/ride/event',a);j=self.reconcile();x=self.call('POST','v2/ride/reconcile',j);self.assertEqual(x[1]['abandoned_session_id'],a['session_id']);self.assertEqual(self.state()['device_epoch'],1);new=self.event(session_generation=2);self.call('POST','v2/ride/event',new);y=self.call('POST','v2/ride/reconcile',j);self.assertTrue(y[1]['duplicate']);self.assertEqual(self.state()['active_session_id'],new['session_id']);self.assertEqual(self.call('POST','v2/ride/reconcile',dict(j,request_id=u()))[1]['code'],'state_changed');self.assertEqual(self.state()['active_session_id'],new['session_id'])
    def test_reconcile_between_read_and_change(self):
        a=self.event();self.call('POST','v2/ride/event',a);j=self.reconcile();self.call('POST','v2/ride/event',dict(a,request_id=u(),seq=2,kind='route_changed'));self.assertEqual(self.call('POST','v2/ride/reconcile',j)[1]['code'],'state_changed');self.assertEqual(self.state()['last_seq'],2)
    def test_failed_write_leaves_protected_orphan(self):
        old=self.s.ledger.path.read_bytes();save=self.s._save
        with patch.object(self.s,'_save',side_effect=OSError('failure')): self.assertEqual(self.reg()[0],503)
        self.assertEqual(old,self.s.ledger.path.read_bytes());self.assertEqual(self.s.ledger.usage()['orphan_blobs'],1);self.assertEqual(self.reg()[0],200);self.assertEqual(self.s.ledger.usage()['orphan_blobs'],0)
    def test_capacity_explicit(self):
        with patch.object(v,'MAX_ARTIFACT_BYTES',1):self.assertEqual(self.reg()[1]['code'],'artifact_capacity')
        self.assertEqual(self.s.ledger.usage()['revisions'],0)
    def test_readonly_and_restore(self):
        self.reg();d=self.deliver();a=self.event();self.call('POST','v2/ride/event',a);before=self.state();self.s.close();dest=Path(self.tmp.name)/'restore';shutil.copytree(self.root,dest);self.s=v.WireService(dest);self.assertEqual(before,self.state());self.assertEqual(self.call('GET','v2/delivery/'+d['delivery_id']+'/blob')[1],A)
    def test_exclusive_owner(self):
        with self.assertRaises(BlockingIOError):v.WireService(self.root)
    def test_concurrent_same_blob(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:results=list(ex.map(lambda _:self.reg(),range(20)))
        self.assertTrue(all(x[0]==200 for x in results));self.assertEqual(len({x[1]['route_id'] for x in results}),1)
    def test_strict_json(self):
        self.assertEqual(self.call('POST','v2/ride/event',b'{"request_id":"x","request_id":"y"}')[0],400)
        self.assertEqual(self.call('POST','v2/ride/event',b'{}')[0],400)
    def test_100_reads_do_not_mutate(self):
        before=self.s.ledger.path.read_bytes()
        for _ in range(100): self.call('GET','v2/delivery');self.state()
        self.assertEqual(before,self.s.ledger.path.read_bytes())
    def test_owner_expiry(self):
        d=self.deliver();req=u();r=self.s.owner_expire(req,self.d,d['delivery_id']);self.assertEqual(r['delivery']['state'],'EXPIRED');self.assertTrue(self.s.owner_expire(req,self.d,d['delivery_id'])['duplicate']);self.assertEqual(self.call('POST','v2/delivery/ack',self.ack(d))[1]['code'],'obsolete_delivery')
    def test_owner_archive_and_view(self):
        r=self.saved();d=self.deliver(r);self.assertEqual(len(self.s.owner_library()['sections']['in_use']),1)
        with self.assertRaises(v.WireError):self.s.owner_archive(u(),r['route_id'],r['revision'],True)
        self.call('POST','v2/delivery/ack',self.ack(d,state='CANCELLED',failure='user'))
        j=self.event(r);self.assertEqual(self.call('POST','v2/ride/event',j)[0],200)
        with self.assertRaises(v.WireError):self.s.owner_archive(u(),r['route_id'],r['revision'],True)
        self.call('POST','v2/ride/event',dict(j,request_id=u(),kind='end',seq=2));self.s.owner_archive(u(),r['route_id'],r['revision'],True)
        sections=self.s.owner_library()['sections'];self.assertEqual(len(sections['archive']),1);self.assertEqual(len(sections['ride_history']),1)
        self.s.owner_archive(u(),r['route_id'],r['revision'],False);self.assertEqual(len(self.s.owner_library()['sections']['saved']),1)
    def test_owner_new_revision_preserves_old_delivery(self):
        a=self.saved();d=self.deliver(a);b=self.s.owner_save(u(),B,a['route_id'],a['revision']);self.assertEqual(b['revision'],2);self.assertEqual(self.call('GET','v2/delivery/'+d['delivery_id']+'/blob')[1],A)
    def test_disabled_http_adapter(self):
        from email.message import Message
        class Dummy:
            headers=Message()
            close_connection=False
            def send(self,*a):self.response=a
        h=Dummy();self.assertFalse(try_handle(h,'GET','/api/nav/ping',self.s))
        self.assertTrue(try_handle(h,'GET','/api/nav/v2/delivery',self.s,secure=True));self.assertEqual(h.response[0],503)
    def test_http_adapter(self):
        service=self.s
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def send(self,status,body,ctype='application/json',extra=None):
                b=body if isinstance(body,bytes) else dump(body);self.send_response(status);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(b)))
                for k,v in (extra or {}).items():self.send_header(k,v)
                self.end_headers();self.wfile.write(b)
            def go(self):
                # Local loopback tests simulate already-verified TLS; no real TLS/CF test.
                if not try_handle(self,self.command,self.path,service,secure=True,enabled=True):self.send(200,{'legacy':True})
            do_GET=do_POST=do_PUT=go
        with http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler) as server:
            worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
            try:
                c=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=5);h={'Authorization':'Bearer '+self.t}
                c.request('GET','/api/nav/ping',headers=h);r=c.getresponse();self.assertEqual(r.status,200);self.assertEqual(json.loads(r.read())['capabilities'],v.CAPABILITIES);c.close()
                c=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=5);c.request('GET','/api/nav/ping');r=c.getresponse();self.assertTrue(json.loads(r.read())['legacy']);c.close()
                c=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=5);i=inspect_ntr(A);hh=dict(h,**{'Content-Type':'application/octet-stream','X-Request-Id':u(),'X-Result-Id':u(),'X-Route-Source':'local','X-Geometry-Sha256':i['geometry_sha256'],'X-Axis-Sha256':i['axis_sha256']});c.request('PUT','/api/nav/v2/route/'+i['blob_sha256'],body=A,headers=hh);r=c.getresponse();self.assertEqual(r.status,200);self.assertEqual(json.loads(r.read())['blob_sha256'],i['blob_sha256']);c.close()
                c=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=5);c.request('POST','/api/nav/v2/ride/event',body=b'{}');r=c.getresponse();self.assertEqual(r.status,401);r.read();c.close()
            finally:server.shutdown();worker.join()

if __name__=='__main__':unittest.main()
