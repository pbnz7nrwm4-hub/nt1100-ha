"""Identity contract; endpoint is read-only after one-time ledger migration."""
import concurrent.futures
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import uuid
import test_route_v2 as base
import test_integration as integration
from route_v2 import WireService, canonical
from route_integrity import atomic_bytes

class ServerIdentity(unittest.TestCase):
    def setUp(self):
        self.w = base.Wire(); self.w.setUp()
        self.addCleanup(self.w.tearDown)
    def call(self, token=None, secure=True):
        return self.w.call('GET','v2/identity',token=token,secure=secure)
    def test_exact_authenticated_identity(self):
        code, j, _ = self.call()
        self.assertEqual(code,200)
        self.assertEqual(set(j),{'ok','identity_version','server_id','device_id'})
        self.assertEqual(j['identity_version'],1)
        self.assertEqual(j['device_id'],self.w.d)
        self.assertEqual(uuid.UUID(j['server_id']).version,4)
        self.assertIn('server_identity_v1',self.w.s.capabilities())
    def test_auth_required(self):
        self.assertEqual(self.call('invalid')[:2],(401,{'ok':False,'code':'unauthorized'}))
        self.assertEqual(self.call(secure=False)[0],403)
    def test_devices_share_server_not_device(self):
        a=self.call()[1]; b=self.call(self.w.t2)[1]
        self.assertEqual(a['server_id'],b['server_id']);self.assertNotEqual(a['device_id'],b['device_id'])
    def test_readonly_and_concurrent(self):
        before=self.w.s.ledger.path.read_bytes()
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            rs=list(ex.map(lambda _:self.call()[1],range(40)))
        self.assertTrue(all(x==rs[0] for x in rs))
        self.assertEqual(before,self.w.s.ledger.path.read_bytes())
    def test_restart(self):
        a=self.call()[1];self.w.s.close();self.w.s=WireService(self.w.root)
        self.assertEqual(a,self.call()[1])
    def test_new_independent_store(self):
        with tempfile.TemporaryDirectory() as d:
            s=WireService(d)
            try:self.assertNotEqual(self.call()[1]['server_id'],s.server_id)
            finally:s.close()
    def test_rotate_same_device_preserves_session_and_request(self):
        event=self.w.event();self.assertEqual(self.w.call('POST','v2/ride/event',event)[0],200)
        a=self.call()[1];state=self.w.state();d,t=self.w.s.owner_issue(self.w.d,rotate=True)
        self.assertEqual(self.call()[0],401);self.assertEqual(a,self.call(t)[1]);self.assertEqual(d,self.w.d)
        self.assertEqual(self.w.call('GET','v2/ride/state',token=t)[1],state)
        self.assertTrue(self.w.call('POST','v2/ride/event',event,token=t)[1]['duplicate'])
    def test_revoked_no_identity(self):
        self.w.s.owner_revoke(self.w.d);self.assertEqual(self.call()[0],401)
    def test_migrate_r5_preserve_history(self):
        e=self.w.event();self.w.call('POST','v2/ride/event',e)
        old=self.w.s.ledger._load();old.pop('wire_server_id');p=self.w.s.ledger.path
        self.w.s.close();atomic_bytes(p,canonical(old));self.w.s=WireService(self.w.root)
        current=self.w.s.ledger._load();current.pop('wire_server_id');self.assertEqual(old,current)
        self.assertEqual(self.w.state()['active_session_id'],e['session_id'])
    def test_corrupt_id_refuses_startup(self):
        s=self.w.s.ledger._load();s['wire_server_id']='bad';p=self.w.s.ledger.path;self.w.s.close();atomic_bytes(p,canonical(s));before=p.read_bytes()
        with self.assertRaises(ValueError):WireService(self.w.root)
        self.assertEqual(before,p.read_bytes())
    def test_identity_change_during_process_fails_closed(self):
        s=self.w.s.ledger._load();s['wire_server_id']=str(uuid.uuid4());atomic_bytes(self.w.s.ledger.path,canonical(s));self.assertEqual(self.call()[:2],(503,{'ok':False,'code':'ledger_unavailable'}))
    def test_restore_keeps_identity_and_session(self):
        e=self.w.event();self.w.call('POST','v2/ride/event',e);identity=self.call()[1];state=self.w.state();self.w.s.close()
        dst=Path(self.w.tmp.name)/'restored';shutil.copytree(self.w.root,dst);self.w.s=WireService(dst)
        self.assertEqual(identity,self.call()[1]);self.assertEqual(state,self.w.state())
    def test_disabled_existing_store_does_not_migrate(self):
        root=Path(self.w.tmp.name)/'disabled';root.mkdir()
        dst=root/'apex-route-v2';self.w.s.close();shutil.copytree(self.w.root,dst)
        p=dst/'ledger.json';state=json.loads(p.read_bytes());state.pop('wire_server_id');atomic_bytes(p,canonical(state));before=p.read_bytes()
        i=integration.Integration(integration.FakeNav(root),root,lambda r:r['blob'])
        try:
            self.assertFalse(i.enabled);self.assertIsNotNone(i.service)
            self.assertIsNone(i.service.server_id);self.assertNotIn('server_identity_v1',i.service.capabilities())
            self.assertEqual(p.read_bytes(),before)
        finally:i.close()
        self.w.s=WireService(self.w.root)
    def test_tls_adapter_identity(self):
        h=integration.RealTLS();h.setUp();self.addCleanup(h.tearDown)
        path='/api/nav/v2/identity';st,j=h.req('GET',path);self.assertEqual(st,200);self.assertEqual(j['device_id'],h.dev['device_id']);self.assertEqual(j['server_id'],h.i.service.server_id)
        self.assertEqual(h.req('GET',path,tls=False,headers={'X-Forwarded-Proto':'https'})[0],403)
        self.assertEqual(h.req('GET',path,headers={'Authorization':'Bearer invalid'})[0],401)
        self.assertEqual(h.req('GET',path,headers={'X-Klucz':'synthetic-legacy'})[1],j)
