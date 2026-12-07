import concurrent.futures
import json
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'ha'/'nt1100_jazdy' if (ROOT/'ha'/'nt1100_jazdy').is_dir() else ROOT.parent/'nt1100_jazdy'))
import route_integrity as ri
from route_inventory import inventory

A=(ROOT/'fixtures/trasa.ntr').read_bytes()
B=(ROOT/'fixtures/demo.ntr').read_bytes()

class Ntr(unittest.TestCase):
    def test_synthetic_route(self):
        x=ri.inspect_ntr(A);self.assertEqual((x['points'],x['legacy_id'],x['legacy_version']), (101,5,777))
        self.assertEqual(x['distance_m'],1997); self.assertEqual(x['time_s_quantized'],110)
    def test_synthetic_demo(self): self.assertEqual(ri.inspect_ntr(B)['points'],1023)
    def test_geometry_independent_of_header(self):
        b=bytearray(A);struct.pack_into('<II',b,8,66,88)
        x,y=ri.inspect_ntr(A),ri.inspect_ntr(bytes(b))
        self.assertEqual(x['geometry_sha256'],y['geometry_sha256']);self.assertNotEqual(x['blob_sha256'],y['blob_sha256'])
    def test_geometry_independent_of_time(self):
        b=bytearray(A);struct.pack_into('<H',b,70+100*14+12,12)
        x,y=ri.inspect_ntr(A),ri.inspect_ntr(bytes(b))
        self.assertEqual(x['geometry_sha256'],y['geometry_sha256']);self.assertNotEqual(x['axis_sha256'],y['axis_sha256'])
    def test_truncation(self):
        with self.assertRaises(ri.Invalid):ri.inspect_ntr(A[:-1])
    def test_trailing(self):
        with self.assertRaises(ri.Invalid):ri.inspect_ntr(A+b'x')
    def test_magic(self):
        with self.assertRaises(ri.Invalid):ri.inspect_ntr(b'FAIL'+A[4:])
    def test_coord(self):
        b=bytearray(A);struct.pack_into('<i',b,70,91_000_000)
        with self.assertRaises(ri.Invalid):ri.inspect_ntr(bytes(b))
    def test_axis(self):
        b=bytearray(A);struct.pack_into('<I',b,70+2*14+8,0)
        with self.assertRaises(ri.Invalid):ri.inspect_ntr(bytes(b))
    def test_time_axis(self):
        b=bytearray(A);struct.pack_into('<H',b,70+100*14+12,0)
        with self.assertRaises(ri.Invalid):ri.inspect_ntr(bytes(b))
    def test_section(self):
        b=bytearray(A);struct.pack_into('<I',b,70+101*14,101)
        with self.assertRaises(ri.Invalid):ri.inspect_ntr(bytes(b))
    def test_waypoint_order(self):
        b=bytearray(A);struct.pack_into('<I',b,len(b)-80,100);struct.pack_into('<I',b,len(b)-40,0)
        with self.assertRaises(ri.Invalid):ri.inspect_ntr(bytes(b))

class Ledger(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)/'ledger';self.l=ri.RouteLedger(self.root)
    def tearDown(self): self.tmp.cleanup()
    def commit(self,req='r1',blob=A,head=0,rid='route',category='saved'):
        return self.l.commit_revision('owner',req,blob,route_id=rid,expected_head=head,source='ha',category=category)
    def enqueue(self,device='apex',req='d1',rev=1):return self.l.enqueue('owner',req,device,'route',rev)
    def ack(self,d,req='a1',state='APPLIED',device=None,rev=None):
        return self.l.acknowledge(device or d['device'],req,d['delivery_id'],d['route_id'],rev or d['revision'],d['blob_sha256'],d['geometry_sha256'],state)
    def ride(self,req,seq,kind,rev=1,session='s1',blob=A,generation=1):return self.l.ride_event('apex',req,session,generation,seq,kind,'route',rev,ri.sha(blob))
    def test_revision_and_immutable_history(self):
        self.commit();self.commit('r2',B,1);self.assertEqual(self.l.read_blob('route',1),A);self.assertEqual(self.l.read_blob('route',2),B)
    def test_commit_idempotent_after_restart(self):
        r=self.commit();self.l=ri.RouteLedger(self.root);self.assertEqual(self.commit(),r);self.assertEqual(self.l.usage()['revisions'],1)
    def test_key_conflict(self):
        self.commit()
        with self.assertRaises(ri.Conflict):self.commit(blob=B)
    def test_stale_head(self):
        self.commit()
        with self.assertRaises(ri.Conflict):self.commit('r2',B,0)
    def test_two_writers_one_owner(self):
        self.commit()
        def write(i):
            try:return self.commit('req'+str(i),B,1)['revision']
            except ri.Conflict:return 'conflict'
        with concurrent.futures.ThreadPoolExecutor(2) as p: r=list(p.map(write,[1,2]))
        self.assertCountEqual(r,[2,'conflict'])
    def test_same_bytes_dedup(self):
        self.commit();self.commit('r2',A,1);self.assertEqual(len(list((self.root/'blobs').glob('*.ntr'))),1)
    def test_saved_no_downgrade(self):
        self.commit()
        with self.assertRaises(ri.Conflict):self.commit('r2',B,1,category='technical')
    def test_pending_restart_and_ack(self):
        self.commit();d=self.enqueue();self.l=ri.RouteLedger(self.root);self.assertEqual(self.ack(d)['state'],'APPLIED');self.assertEqual(self.l.usage()['pending'],0)
    def test_two_devices(self):
        self.commit();d=self.enqueue();e=self.enqueue('esp','d2');self.ack(d);self.assertEqual(self.l.usage()['pending'],1);self.ack(e,'a2');self.assertEqual(self.l.usage()['pending'],0)
    def test_superseded(self):
        self.commit();d=self.enqueue();self.commit('r2',B,1);e=self.enqueue(req='d2',rev=2)
        with self.assertRaises(ri.Conflict):self.ack(d)
        self.assertEqual(self.ack(e)['state'],'APPLIED')
    def test_wrong_device(self):
        self.commit();d=self.enqueue()
        with self.assertRaises(ri.Conflict):self.ack(d,device='wrong')
    def test_wrong_revision(self):
        self.commit();d=self.enqueue()
        with self.assertRaises(ri.Conflict):self.ack(d,rev=2)
    def test_wrong_digest(self):
        self.commit();d=self.enqueue();d['geometry_sha256']='a'*64
        with self.assertRaises(ri.Conflict):self.ack(d)
    def test_lost_ack_response(self):
        self.commit();d=self.enqueue();r=self.ack(d);self.l=ri.RouteLedger(self.root);self.assertEqual(self.ack(d),r)
    def test_failed_delivery_not_applied(self):
        self.commit();d=self.enqueue();self.ack(d,state='FAILED')
        with self.assertRaises(ri.Conflict):self.ack(d,'a2')
    def test_historical_revision_and_end(self):
        self.commit();self.ride('start',1,'start');self.commit('r2',B,1);self.ride('change',2,'route_changed',2,blob=B);self.ride('end',3,'end',2,blob=B)
        self.assertEqual(self.l.usage()['references_by_kind']['ride_history'],2);self.assertEqual(self.l.usage()['active_rides'],0)
    def test_old_session(self):
        self.commit();self.ride('start',1,'start');self.ride('end',2,'end')
        with self.assertRaises(ri.Conflict):self.ride('late',3,'route_changed')
    def test_late_unknown_session_start(self):
        self.commit();self.ride('start',1,'start');self.ride('end',2,'end')
        self.l=ri.RouteLedger(self.root)
        with self.assertRaises(ri.Conflict):self.ride('late',1,'start',session='unknown')
        self.ride('next',1,'start',session='s2',generation=2)
        with self.assertRaises(ri.Conflict):self.ride('late2',2,'end',session='s2',generation=1)
    def test_out_of_order(self):
        self.commit();self.ride('start',1,'start')
        with self.assertRaises(ri.Conflict):self.ride('end',3,'end')
    def test_lost_end_response(self):
        self.commit();self.ride('start',1,'start');r=self.ride('end',2,'end');self.l=ri.RouteLedger(self.root);self.assertEqual(self.ride('end',2,'end'),r)
    def test_archive_pending(self):
        self.commit();self.enqueue()
        with self.assertRaises(ri.Conflict):self.l.set_archived('owner','ar','route',1,True)
    def test_archive_active(self):
        self.commit();self.ride('start',1,'start')
        with self.assertRaises(ri.Conflict):self.l.set_archived('owner','ar','route',1,True)
    def test_archive_restore(self):
        self.commit();self.l.set_archived('owner','ar','route',1,True)
        with self.assertRaises(ri.Conflict):self.enqueue()
        self.assertEqual(self.l.read_blob('route',1),A);self.l.set_archived('owner','restore','route',1,False);self.enqueue()
    def test_failed_commit_keeps_previous_and_protects_orphan(self):
        self.commit();original=ri.atomic_bytes
        def fail_index(p,b):
            if p==self.root/'ledger.json':raise OSError('injected')
            return original(p,b)
        with patch.object(ri,'atomic_bytes',side_effect=fail_index):
            with self.assertRaises(OSError):self.commit('r2',B,1)
        self.l=ri.RouteLedger(self.root);self.assertEqual(self.l.read_blob('route',1),A);self.assertEqual(self.l.usage()['orphan_blobs'],1);self.assertEqual(self.l.usage()['revisions'],1)
    def test_missing_blob_blocks_delivery(self):
        self.commit();(self.root/'blobs'/(ri.sha(A)+'.ntr')).unlink()
        with self.assertRaises(ri.Invalid):self.enqueue()
        self.assertEqual(self.l.usage()['missing_blobs'],1)
    def test_corrupt_blob(self):
        self.commit();(self.root/'blobs'/(ri.sha(A)+'.ntr')).write_bytes(B)
        with self.assertRaises(ri.Invalid):self.l.read_blob('route',1)
    def test_corrupt_index_no_reset(self):
        self.commit();self.l.path.write_text('{')
        with self.assertRaises(ri.Conflict):ri.RouteLedger(self.root)
        self.assertEqual(self.l.path.read_text(),'{')
    def test_missing_index_no_reset(self):
        self.commit();self.l.path.unlink()
        with self.assertRaises(ri.Invalid):ri.RouteLedger(self.root)
    def test_isolated_copy_restore(self):
        self.commit();self.enqueue();self.ride('start',1,'start')
        copy=Path(self.tmp.name)/'restored';shutil.copytree(self.root,copy);l2=ri.RouteLedger(copy)
        self.assertEqual(self.l.usage(),l2.usage());self.assertEqual(l2.read_blob('route',1),A)
    def test_100_preview_inspections_no_writes(self):
        before=self.l.path.read_bytes()
        for _ in range(100):ri.inspect_ntr(A)
        self.assertEqual(self.l.path.read_bytes(),before);self.assertEqual(self.l.usage()['revisions'],0)

class Inventory(unittest.TestCase):
    def test_legacy_readonly_aggregate(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);share=root/'share';nav=share/'nawigacja';routes=nav/'trasy';routes.mkdir(parents=True);data=root/'data';data.mkdir()
            (nav/'trasy.json').write_text(json.dumps({'current':1,'routes':[{'id':1,'source':'gpx','zapisana':True,'name':'PRIVATE'},{'id':2,'source':'private-source','zapisana':False}]}))
            (data/'nawigacja.json').write_text(json.dumps({'jazdy':{'PRIVATEDEVICE':{'rid':2}},'current_history':[{'rid':5}],'przesylki':{'OTHER':{'rid':2,'stan':'czeka'}}}))
            (routes/'1.json').write_text('{}');(routes/'1.ntr').write_bytes(A);(routes/'3.ntr').write_bytes(B)
            before={p:p.read_bytes() for p in root.rglob('*') if p.is_file()};r=inventory(share,data,now=10000)
            self.assertTrue(r['observed_stable']);self.assertEqual(r['missing_index_files'],2);self.assertEqual(r['unindexed_files'],1);self.assertEqual(r['missing_index_references']['current_history_limited'],1)
            self.assertFalse(r['deletion_allowed']);self.assertNotIn('PRIVATE',json.dumps(r));self.assertNotIn('private-source',json.dumps(r));self.assertEqual(before,{p:p.read_bytes() for p in root.rglob('*') if p.is_file()})

if __name__=='__main__':unittest.main()
