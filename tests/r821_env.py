#!/usr/bin/env python3
"""R8.2.1 shared synthetic environment for library tests (helper, not a test module).

Starts the REAL add-on classes (server.Page / server.Ingest, nav.Nav, navapi, route_v2_integration.Integration) over a
temporary synthetic data directory and populates ONE scenario that contains every row kind of the shared library:
legacy saved / explicitly kept / unknown / technical (11) / stale ride / active / archived, an exact capture (deduplicated),
a capture of a different revision (stays visible), v2 saved aliases (also archived), an owner-created v2 artifact,
a test-profile device with its own saved row (must stay hidden) and two normal devices.

Modes (always a fresh process, because server.py reads its configuration from the environment at import):
  r821_env.py serve   -> prints one JSON line {page,ingest_tls,owner,cert,...} then serves until stdin is closed
  r821_env.py dump    -> prints one JSON document with the REAL owner-library response and the legacy /api/nav/routes data
No external network, no Home Assistant, no production secrets. All coordinates are synthetic.
"""
import base64, copy, hashlib, http.client, http.server, json, os, pathlib, secrets, ssl, subprocess, sys, tempfile, threading, time, uuid

HERE = pathlib.Path(__file__).resolve().parent
ADDON = HERE.parent / 'nt1100_jazdy'


def compact(x):
    return json.dumps(x, separators=(',', ':'), ensure_ascii=False, sort_keys=True).encode()


def sha(x):
    return hashlib.sha256(x).hexdigest()


def uid():
    return str(uuid.uuid4())


def request_id(i):
    return str(uuid.UUID(bytes=hashlib.md5(('nt1100.save-intent.v1:' + i).encode()).digest(), version=3))


class Env:
    def __init__(self, tmp, tls=True):
        self.tmp = pathlib.Path(tmp)
        for sub in ('share', 'data', 'fw'):
            (self.tmp / sub).mkdir(exist_ok=True)
        os.environ.update(NT_SHARE=str(self.tmp / 'share'), NT_DATA=str(self.tmp / 'data'), NT_INGRESS_PEERS='127.0.0.1', NT_INGRESS_PORT='0',
                          NT_INGEST_PORT='0', NT_WEATHER='0', SUPERVISOR_TOKEN='', NT_FIRMWARE=str(self.tmp / 'fw'), NT_WWW=str(ADDON / 'www'),
                          NT_SUPERVISOR='http://127.0.0.1:1')
        os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
        sys.dont_write_bytecode = True
        sys.path.insert(0, str(ADDON))
        global srv, nav, navapi, Integration, inspect_ntr
        import server as srv, nav, navapi
        from route_v2_integration import Integration
        from route_integrity import inspect_ntr
        srv.log = lambda *a: None
        self.owner = secrets.token_urlsafe(32)
        cfg = {'enabled': True, 'saved_routes_enabled': True, 'owner_secret_sha256': sha(self.owner.encode())}
        p = self.tmp / 'data/apex-route-v2.json'
        p.write_bytes(compact(cfg))
        p.chmod(0o600)
        self.n = nav.Nav(srv.SHARE, srv.DATA, lambda: {}, srv.log)
        self.i = Integration(self.n, srv.DATA, nav.pack_ntr, srv.log)
        navapi.SRV = srv
        navapi.NAV = self.n
        navapi.P1 = self.i
        navapi.PREVIEW_IDS.clear()
        navapi.PLANS.clear()
        assert self.i.enabled
        conf = self.tmp / 'tls.cnf'
        conf.write_text('[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=ext\n[dn]\nCN=localhost\n[ext]\nsubjectAltName=DNS:localhost\n')
        self.cert, self.key = self.tmp / 'cert.pem', self.tmp / 'key.pem'
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1', '-config', str(conf), '-keyout', str(self.key),
                        '-out', str(self.cert)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(self.cert, self.key)
        self.trust = ssl.create_default_context(cafile=str(self.cert))
        self.servers = []
        for handler, use_tls in ((srv.Ingest, True), (srv.Page, False)):
            h = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
            h.daemon_threads = True
            if use_tls:
                h.socket = ctx.wrap_socket(h.socket, server_side=True)
            t = threading.Thread(target=h.serve_forever, daemon=True)
            t.start()
            self.servers.append((h, t, use_tls))
        self.names = {}

    # ---- plumbing
    def req(self, which, method, path, body=None, headers=None):
        h, _, tls = self.servers[which]
        c = http.client.HTTPSConnection('localhost', h.server_port, context=self.trust, timeout=15) if tls else http.client.HTTPConnection('127.0.0.1', h.server_port, timeout=15)
        hdr = dict(headers or {})
        if isinstance(body, dict):
            body = compact(body)
            hdr['Content-Type'] = 'application/json'
        try:
            c.request(method, path, body, hdr)
            r = c.getresponse()
            raw = r.read()
            return r.status, (json.loads(raw) if r.getheader('Content-Type', '').startswith('application/json') else raw), dict(r.getheaders())
        finally:
            c.close()

    def ok(self, r, status=200):
        assert r[0] in ((status,) if isinstance(status, int) else status), (r[0], r[1])
        return r[1]

    def owner_h(self):
        return {'X-Apex-Owner': self.owner}

    # ---- legacy
    def route(self, name, k, saved):
        d = 0.0005 * k
        r = self.n.build_route([(50. + d, 19. + d), (50.001 + d, 19.001 + d), (50.002 + d, 19.003 + d * 2)], name, 'gpx', variant='szybko', with_weather=False)
        rid = self.n.store_route(r, False, zapisana=saved)
        self.names[name] = rid
        return rid

    def untech(self, rid):
        idx = self.n.index()
        for x in idx['routes']:
            if x['id'] == rid:
                x.pop('library_technical', None)
        self.n.save_index(idx)

    def enroll(self, legacy, label):
        self.ok(self.req(0, 'GET', '/api/nav/ping?dev=%s&dn=%s' % (legacy, label.replace(' ','%20')), headers={'X-Klucz': srv.screen_key()}))
        d = self.ok(self.req(1, 'POST', '/api/nav/p1/device/issue', {'legacy_device': legacy}, self.owner_h()))
        self.ok(self.req(1, 'POST', '/api/nav/p1/device/save-grant', {'device_id': d['device_id'], 'enabled': True, 'request_id': uid()}, self.owner_h()), (200, 201))
        return d

    def blob(self, name, k):
        d = 0.0005 * k
        r = self.n.build_route([(51. + d, 20. + d), (51.001 + d, 20.001 + d), (51.002 + d, 20.003 + d * 2)], name, 'gpx', variant='szybko', with_weather=False)
        raw = nav.pack_ntr(r)
        return raw, inspect_ntr(raw)

    def register(self, token, raw, info):
        h = {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/octet-stream', 'X-Request-Id': uid(), 'X-Result-Id': uid(), 'X-Route-Source': 'local',
             'X-Geometry-Sha256': info['geometry_sha256'], 'X-Axis-Sha256': info['axis_sha256']}
        return self.ok(self.req(0, 'PUT', '/api/nav/v2/route/' + info['blob_sha256'], raw, h))

    def save_intent(self, token, info, name):
        j = uid()
        body = dict(intent_id=j, request_id=request_id(j), created_at_ms=1796640000000 + len(self.names), name=name, blob_sha256=info['blob_sha256'],
                    geometry_sha256=info['geometry_sha256'], result_id=None, route_id=None, revision=None, ride_session_id=None)
        r = self.req(0, 'PUT', '/api/nav/v2/saved-route/' + j, compact(body), {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json', 'X-Request-Id': body['request_id']})
        self.ok(r, 201)
        return r[1]

    # ---- the scenario
    def populate(self):
        n, i = self.n, self.i
        self.ids = {}
        self.ids['saved'] = self.route('Legacy saved', 1, True)
        self.ids['kept_src'] = self.route('Legacy kept', 2, False)
        self.untech(self.ids['kept_src'])
        assert n.library_promote(self.ids['kept_src'], next(x for x in n.index()['routes'] if x['id'] == self.ids['kept_src'])['version'], 0) == 'ok'
        self.ids['unknown'] = self.route('Legacy unknown', 3, False)
        self.untech(self.ids['unknown'])
        for k in range(11):
            self.route('Technical %02d' % k, 10 + k, False)
        self.ids['active'] = self.route('Legacy active', 4, False)
        self.untech(self.ids['active'])
        self.ids['stale'] = self.route('Legacy stale ride', 5, False)
        self.untech(self.ids['stale'])
        self.ids['archived'] = self.route('Legacy archived', 6, True)
        idx = n.index()
        ver = next(x for x in idx['routes'] if x['id'] == self.ids['archived'])['version']
        assert n.library_archive(self.ids['archived'], ver, True, 0) == 'ok'
        with n.lock:
            idx = n.index()
            idx['current'] = self.ids['active']
            n.save_index(idx)
            n.state.setdefault('jazdy', {})['oldtablet'] = {'rid': self.ids['stale'], 't': time.time() - 86400 * 3, 'zrodlo': 'apex'}
            n.state.setdefault('przesylki', {})['oldscreen'] = {'rid': self.ids['saved'], 'stan': 'czeka', 'name': 'Legacy saved', 't': time.time()}
            n.save_state()
        self.ids['exact'] = self.route('Legacy exact capture', 7, True)
        self.ids['diff'] = self.route('Legacy different revision', 8, True)
        self.ids['advanced'] = self.route('Legacy exact then v2 head advanced', 9, True)
        self.a = self.enroll('tabletA', 'Tablet A')
        self.b = self.enroll('tabletB', 'Tablet B')
        i.capture(self.ids['exact'])
        i.capture(self.ids['diff'])
        cap_adv = i.capture(self.ids['advanced'])
        raw_adv, _ = self.blob('Advanced v2 head', 5)         # another v2 revision of the SAME route: legacy link stays exact for revision 1 only
        i.service.owner_save(uid(), raw_adv, cap_adv['route_id'], 1)
        r = n.route(self.ids['diff'])
        r['name'] = 'Legacy different revision (edited)'
        n.store_route(r, False, replace=True)                       # legacy moved on: link is no longer exact, the v2 revision stays visible
        # v2: explicit saved aliases of device A, one archived
        raw, info = self.blob('V2 saved alias', 1)
        self.register(self.a['token'], raw, info)
        self.v2_saved = self.save_intent(self.a['token'], info, 'V2 saved alias')
        raw2, info2 = self.blob('V2 saved archived', 2)
        self.register(self.a['token'], raw2, info2)
        s2 = self.save_intent(self.a['token'], info2, 'V2 saved archived')
        self.ok(self.req(0, 'POST', '/api/nav/v2/saved-route/%s/archive' % s2['saved_id'], dict(request_id=uid(), expected_meta_version=1, archived=True), {'Authorization': 'Bearer ' + self.a['token']}))
        # one finished v2 ride on the first alias (appears once in the history)
        sid, rid_, rev_ = uid(), s2['route_id'], s2['revision']
        rid1, rev1 = self.v2_saved['route_id'], self.v2_saved['revision']
        for seq, kind in ((1, 'start'), (2, 'end')):
            self.ok(self.req(0, 'POST', '/api/nav/v2/ride/event', dict(request_id=uid(), session_id=sid, session_generation=1, seq=seq, kind=kind, route_id=rid1, revision=rev1,
                    blob_sha256=info['blob_sha256'], result_id=uid(), source='local', client_ts_ms=1796640000000 + seq), {'Authorization': 'Bearer ' + self.a['token']}))
        # v2 owner artifact without a legacy twin
        raw3, info3 = self.blob('V2 owner artifact', 3)
        self.owner_artifact = i.service.owner_save(uid(), raw3, uid())
        # test profile: own device + saved row, hidden from the normal view
        t = self.ok(self.req(1, 'POST', '/api/nav/p1/device/issue-test', {'request_id': uid(), 'label': 'Synthetic test device'}, self.owner_h()), (200, 201))
        self.test_dev = t
        raw4, info4 = self.blob('Test profile route', 4)
        self.register(t['token'], raw4, info4)
        self.test_saved = self.save_intent(t['token'], info4, 'Test profile route')
        self.test_route = {'route_id': self.test_saved['route_id'], 'revision': self.test_saved['revision'], 'saved_id': self.test_saved['saved_id'], 'blob_sha256': info4['blob_sha256']}
        return self

    def close(self):
        for h, t, _ in self.servers:
            h.shutdown()
            h.server_close()
            t.join()
        self.i.close()
        navapi.P1 = None

    def legacy_view(self):
        """What GET /api/nav/routes serves (the same calls as navapi.page_get)."""
        with self.n.lock:
            lst = self.n.list_routes()
            lst['library'] = self.n.library_routes()
        lst.update(devices=navapi.devices(), settings=dict(self.n.settings(), tomtom_key=False, here_key=False, google_key=False))
        return json.loads(json.dumps(lst))


class Live:
    """Client side (no server import): runs `r821_env.py serve` as a child process and talks to its REAL listeners."""
    def __init__(self):
        self.p = subprocess.Popen([sys.executable, '-I', str(HERE / 'r821_env.py'), 'serve'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=str(HERE.parent))
        line = self.p.stdout.readline()
        if not line:
            raise RuntimeError('r821_env did not start')
        self.info = json.loads(line)
        self.owner = self.info['owner']
        self.trust = ssl.create_default_context(cafile=self.info['cert'])

    def req(self, which, method, path, body=None, headers=None):
        """which: 'page' (owner API + UI over plain HTTP, ingress peer) or 'tls' (device API)."""
        hdr = dict(headers or {})
        if isinstance(body, dict):
            body = compact(body)
            hdr['Content-Type'] = 'application/json'
        c = (http.client.HTTPConnection('127.0.0.1', self.info['page'], timeout=20) if which == 'page'
             else http.client.HTTPSConnection('localhost', self.info['ingest_tls'], context=self.trust, timeout=20))
        try:
            c.request(method, path, body, hdr)
            r = c.getresponse()
            raw = r.read()
            return r.status, (json.loads(raw) if r.getheader('Content-Type', '').startswith('application/json') else raw), dict(r.getheaders())
        finally:
            c.close()

    def own(self, method, path, body=None, key=None):
        return self.req('page', method, '/api/nav/p1/' + path if not path.startswith('/') else path, body, {'X-Apex-Owner': self.owner if key is None else key})

    def library(self):
        st, j, _ = self.own('GET', 'library')
        assert st == 200, (st, j)
        return j

    def bearer(self, token):
        return {'Authorization': 'Bearer ' + token}

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(timeout=20)
        except Exception:
            self.p.kill()
        finally:
            self.p.stdout.close()


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else 'serve'
    with tempfile.TemporaryDirectory(prefix='r821-env-') as tmp:
        e = Env(tmp).populate()
        try:
            if mode == 'dump':
                st, lib, _ = e.req(1, 'GET', '/api/nav/p1/library', headers=e.owner_h())
                assert st == 200, (st, lib)
                blobs = {}
                for r in lib['rows']:
                    if r.get('blob_url'):
                        s2, data, _ = e.req(1, 'GET', '/' + r['blob_url'], headers=e.owner_h())
                        assert s2 == 200
                        blobs[r['blob_url']] = base64.b64encode(data).decode()
                print(json.dumps({'owner': e.owner, 'library': lib, 'legacy_view': e.legacy_view(), 'blobs': blobs, 'ids': e.ids}))
            else:
                print(json.dumps({'page': e.servers[1][0].server_port, 'ingest_tls': e.servers[0][0].server_port, 'owner': e.owner, 'cert': str(e.cert),
                                  'ids': e.ids, 'tabletA': e.a, 'tabletB': e.b, 'test_device': e.test_dev, 'v2_saved_id': e.v2_saved['saved_id'],
                                  'owner_artifact': e.owner_artifact['route_id'], 'routes_dir': e.n.routes_dir,
                                  'test_route': e.test_route}), flush=True)
                sys.stdin.read()
        finally:
            e.close()


if __name__ == '__main__':
    main()
