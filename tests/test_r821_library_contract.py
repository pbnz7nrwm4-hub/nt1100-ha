"""R8.2.1 (F01, F03, F04 backend): the REAL owner library over REAL listeners (server.Page + server.Ingest, subprocess).
`rows` is the single canonical contract; legacy rows come from the one Nav.library_routes() projection; v2 rows are real
SavedRoutes / v2 artifacts; the owner endpoints for show/send/archive/restore exist for every announced `can`.
No mocks: tests/r821_env.py builds a synthetic scenario and serves it."""
import hashlib
import json
import os
import re
import sys
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from r821_env import Live  # noqa: E402


def sha(b):
    return hashlib.sha256(b).hexdigest()


def uid():
    return str(uuid.uuid4())


class Read(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.L = Live()
        cls.lib = cls.L.library()
        cls.rows = {r['key']: r for r in cls.lib['rows']}
        cls.by_name = {}
        for r in cls.lib['rows']:
            cls.by_name.setdefault(r.get('name'), []).append(r)
        st, cls.legacy, _ = cls.L.req('page', 'GET', '/api/nav/routes')
        assert st == 200

    @classmethod
    def tearDownClass(cls):
        cls.L.close()

    def test_rows_are_the_canonical_contract(self):
        lib = self.lib
        self.assertEqual(lib['schema'], 2)
        self.assertEqual(lib['projection_status'], 'complete')
        self.assertFalse(lib['partial'])
        self.assertEqual(len(self.rows), len(lib['rows']), 'keys are unique')
        for r in lib['rows']:
            self.assertIn(r['row_kind'], ('legacy', 'v2_owner', 'v2_saved'))
            self.assertIn(r['section'], ('saved', 'in_use', 'review', 'technical', 'archive'))
            self.assertTrue(r['key'].startswith({'legacy': 'legacy:', 'v2_owner': 'v2-owner:', 'v2_saved': 'v2-saved:'}[r['row_kind']]))
            self.assertEqual(set(r['can']) - {'show', 'send', 'gpx', 'keep', 'archive', 'restore'}, set())
            self.assertTrue(all(type(v) is bool for v in r['can'].values()), r['key'])
            self.assertIs(type(r['in_use']), bool)
            self.assertIs(type(r['archived']), bool)
        self.assertEqual(sum(lib['counts'].values()), len(lib['rows']))

    def test_every_logical_item_appears_once(self):
        # one row per saved record: no legacy twin of a captured saved route, no v2_owner twin of a v2_saved alias
        names = [r['name'] for r in self.lib['rows']]
        for once in ('Legacy saved', 'Legacy exact capture', 'V2 saved alias', 'V2 saved archived', 'V2 owner artifact', 'Legacy kept', 'Legacy unknown'):
            self.assertEqual(names.count(once), 1, once)
        hid = {(h.get('reason'), h['route_id']) for h in self.lib['hidden_duplicates']}
        self.assertEqual(sum(1 for h in self.lib['hidden_duplicates'] if h.get('reason') == 'saved_alias'), 2)
        self.assertEqual(sum(1 for h in self.lib['hidden_duplicates'] if h.get('legacy_id') == self.L.info['ids']['exact']), 1)
        self.assertEqual(len(hid), 3)

    def test_legacy_rows_come_from_the_one_projection(self):
        proj = self.legacy['library']['sections']
        flat = {r['id']: (k, r) for k, rs in proj.items() for r in rs}
        legacy_rows = {r['id']: r for r in self.lib['rows'] if r['row_kind'] == 'legacy'}
        self.assertEqual(set(flat), set(legacy_rows), 'exactly the rows of Nav.library_routes()')
        for rid, (cat, p) in flat.items():
            r = legacy_rows[rid]
            self.assertEqual(r['section'], cat, rid)
            for k in ('version', 'library_meta_version', 'effective_saved', 'km', 'min'):
                self.assertEqual(r[k], p[k] if k in p else r[k], (rid, k))
            self.assertEqual(r['referenced'], p['referenced'])
            self.assertEqual(r['in_use'], p['referenced'])
            self.assertEqual(r['stale_ride'], bool(p.get('stale_ride')))
            self.assertEqual(r['archived'], p.get('library_archived') is True)
            self.assertEqual(r['key'], 'legacy:%d' % rid)

    def test_sections_stale_kept_technical_archive(self):
        ids = self.L.info['ids']
        sec = lambda name: self.by_name[name][0]['section']
        self.assertEqual(sec('Legacy saved'), 'saved')
        self.assertTrue(self.by_name['Legacy saved'][0]['in_use'], 'a saved route in use keeps its identity and is marked, not duplicated')
        self.assertEqual(sec('Legacy kept'), 'saved')
        self.assertTrue(self.rows['legacy:%d' % ids['kept_src']]['effective_saved'])
        self.assertFalse(self.rows['legacy:%d' % ids['kept_src']]['zapisana'], 'original flag untouched, only the explicit keep marker')
        self.assertEqual(sec('Legacy unknown'), 'review')
        self.assertEqual(sec('Legacy active'), 'in_use')
        self.assertEqual(sec('Legacy stale ride'), 'review')
        self.assertTrue(self.by_name['Legacy stale ride'][0]['stale_ride'])
        self.assertFalse(self.by_name['Legacy stale ride'][0]['in_use'], 'a silent old ride is for review, not in use')
        self.assertEqual(sec('Legacy archived'), 'archive')
        tech = [r for r in self.lib['rows'] if r['row_kind'] == 'legacy' and r['section'] == 'technical']
        self.assertEqual(len(tech), 11)
        self.assertFalse(any(r['in_use'] for r in tech))

    def test_exact_capture_dedup_and_different_revision(self):
        ids = self.L.info['ids']
        self.assertEqual(self.rows['legacy:%d' % ids['exact']]['link_state'], 'exact')
        self.assertFalse([r for r in self.lib['rows'] if r['row_kind'] == 'v2_owner' and r.get('legacy_id') == ids['exact']])
        d = self.rows['legacy:%d' % ids['diff']]
        self.assertEqual(d['link_state'], 'mismatch')
        v2 = [r for r in self.lib['rows'] if r['row_kind'] == 'v2_owner' and r.get('legacy_id') == ids['diff']]
        self.assertEqual(len(v2), 1)
        self.assertEqual(v2[0]['link_state'], 'different_revision')
        self.assertEqual(v2[0]['section'], 'review')
        self.assertEqual(v2[0]['revision'], d['linked_revision'])

    def test_exact_link_hides_only_the_linked_revision(self):
        ids = self.L.info['ids']
        leg = self.rows['legacy:%d' % ids['advanced']]
        self.assertEqual(leg['link_state'], 'exact', 'the legacy pair is still exactly what was captured as revision 1')
        v2 = [r for r in self.lib['rows'] if r['row_kind'] == 'v2_owner' and r.get('legacy_id') == ids['advanced']]
        self.assertEqual(len(v2), 1, 'revision 2 of the same route is not a duplicate of the legacy row')
        self.assertEqual((v2[0]['revision'], leg['linked_revision']), (2, 1))
        self.assertEqual(v2[0]['link_state'], 'different_revision')

    def test_test_profile_and_secrets_never_leave_the_owner_view(self):
        raw = json.dumps(self.lib)
        info = self.L.info
        self.assertNotIn('Test profile route', raw)
        self.assertNotIn(info['test_device']['device_id'], raw)
        self.assertNotIn(info['test_route']['route_id'], raw)
        for secret in (self.L.owner, info['tabletA']['token'], info['tabletB']['token'], info['test_device']['token']):
            self.assertNotIn(secret, raw)
        self.assertNotIn('token_sha256', raw)
        self.assertTrue(self.lib['test_profile_hidden'])

    def test_devices_are_active_normal_only_without_secrets(self):
        devs = self.lib['devices']
        self.assertEqual({d['device_id'] for d in devs}, {self.L.info['tabletA']['device_id'], self.L.info['tabletB']['device_id']})
        for d in devs:
            self.assertEqual(set(d), {'device_id', 'name'})
        self.assertEqual({d['name'] for d in devs}, {'Tablet A', 'Tablet B'})

    def test_blob_urls_are_relative_same_origin_and_exact(self):
        urls = [r for r in self.lib['rows'] if r['row_kind'] != 'legacy']
        self.assertTrue(urls)
        for r in urls:
            u = r['blob_url']
            self.assertRegex(u, r'\Aapi/nav/p1/(saved-route/[0-9a-f-]{36}|route/[0-9a-f-]{36}/[0-9]+)/blob\Z')
            self.assertNotRegex(u, r'^(?:[a-z]+:)?//')
            st, data, h = self.L.own('GET', '/' + u)
            self.assertEqual(st, 200, u)
            self.assertEqual(sha(data), r['blob_sha256'], u)
            self.assertEqual(h.get('X-Blob-Sha256'), r['blob_sha256'])
        self.assertEqual(self.L.own('GET', '/' + urls[0]['blob_url'], key='x' * 43)[0], 403)
        self.assertEqual(self.L.req('page', 'GET', '/' + urls[0]['blob_url'])[0], 403)

    def test_owner_route_blob_hides_test_profile_and_unknown(self):
        t = self.L.info['test_route']
        self.assertEqual(self.L.own('GET', 'route/%s/%d/blob' % (t['route_id'], t['revision']))[0], 404)
        own = next(r for r in self.lib['rows'] if r['row_kind'] == 'v2_owner')
        self.assertEqual(self.L.own('GET', 'route/%s/%d/blob' % (own['route_id'], own['revision'] + 5))[0], 404)
        self.assertEqual(self.L.own('GET', 'route/%s/x/blob' % own['route_id'])[0], 404)
        self.assertEqual(self.L.own('GET', 'route/not-a-uuid/1/blob')[0], 400)

    def test_can_flags_follow_real_state(self):
        ids = self.L.info['ids']
        self.assertFalse(self.rows['legacy:%d' % ids['active']]['can']['archive'], 'active route: no archive offered')
        self.assertFalse(self.rows['legacy:%d' % ids['saved']]['can']['archive'], 'saved route with a pending delivery')
        self.assertTrue(self.rows['legacy:%d' % ids['archived']]['can']['restore'])
        self.assertFalse(self.rows['legacy:%d' % ids['archived']]['can']['archive'])
        self.assertTrue(self.rows['legacy:%d' % ids['unknown']]['can']['keep'])
        self.assertFalse(self.rows['legacy:%d' % ids['saved']]['can']['keep'])
        arch = self.by_name['V2 saved archived'][0]
        self.assertEqual((arch['section'], arch['can']['restore'], arch['can']['archive'], arch['can']['send']), ('archive', True, False, False))
        live = self.by_name['V2 saved alias'][0]
        self.assertEqual((live['can']['show'], live['can']['send'], live['can']['archive']), (True, True, True))

    def test_history_is_one_entry_per_logical_session(self):
        h = self.lib['history']
        self.assertEqual(len(h), 1)
        self.assertEqual(h[0]['row_kind'], 'v2_ride')
        self.assertEqual(len({x['session_id'] for x in h}), len(h))

    def test_owner_authorisation_required(self):
        self.assertEqual(self.L.req('page', 'GET', '/api/nav/p1/library')[0], 403)
        self.assertEqual(self.L.own('GET', 'library', key='y' * 43)[0], 403)

    def test_old_fields_kept_for_administration(self):
        for k in ('sections', 'legacy', 'saved_routes'):
            self.assertIn(k, self.lib)


class Act(unittest.TestCase):
    """Owner actions on a fresh real environment: send/archive/restore/promote + capture."""

    def setUp(self):
        self.L = Live()
        self.lib = self.L.library()
        self.rows = {r['key']: r for r in self.lib['rows']}
        self.by = {}
        for r in self.lib['rows']:
            self.by.setdefault(r['name'], r)

    def tearDown(self):
        self.L.close()

    def delivery(self, dev):
        st, j, _ = self.L.req('tls', 'GET', '/api/nav/v2/delivery', headers=self.L.bearer(self.L.info[dev]['token']))
        self.assertEqual(st, 200, j)
        return j['delivery']

    def test_send_saved_to_normal_device_exact_blob(self):
        r = self.by['V2 saved alias']
        a = self.L.info['tabletA']
        st, j, _ = self.L.own('POST', 'saved-route/%s/deliver' % r['saved_id'], dict(request_id=uid(), device_id=a['device_id'], blob_sha256=r['blob_sha256']))
        self.assertEqual(st, 200, j)
        d = self.delivery('tabletA')
        self.assertEqual((d['route_id'], d['revision'], d['blob_sha256']), (r['route_id'], r['revision'], r['blob_sha256']))
        self.assertEqual(self.delivery('tabletB'), None)
        st, data, _ = self.L.req('tls', 'GET', '/api/nav/v2/delivery/%s/blob' % d['delivery_id'], headers=self.L.bearer(a['token']))
        self.assertEqual(sha(data), r['blob_sha256'])
        again = self.L.library()
        self.assertTrue(next(x for x in again['rows'] if x['key'] == r['key'])['in_use'])

    def test_send_owner_artifact_exact_revision_and_cas(self):
        r = self.by['V2 owner artifact']
        b = self.L.info['tabletB']
        path = 'route/%s/%d/deliver' % (r['route_id'], r['revision'])
        st, j, _ = self.L.own('POST', path, dict(request_id=uid(), device_id=b['device_id'], blob_sha256='0' * 64))
        self.assertEqual((st, j['code']), (409, 'revision_conflict'))
        self.assertIsNone(self.delivery('tabletB'))
        st, j, _ = self.L.own('POST', path, dict(request_id=uid(), device_id=b['device_id']))
        self.assertEqual(st, 400, 'blob_sha256 is mandatory (CAS)')
        st, j, _ = self.L.own('POST', path, dict(request_id=uid(), device_id=b['device_id'], blob_sha256=r['blob_sha256']))
        self.assertEqual(st, 200, j)
        d = self.delivery('tabletB')
        self.assertEqual((d['route_id'], d['revision'], d['blob_sha256']), (r['route_id'], r['revision'], r['blob_sha256']))

    def test_normal_artifact_never_reaches_a_test_device(self):
        t = self.L.info['test_device']
        r = self.by['V2 saved alias']
        st, j, _ = self.L.own('POST', 'saved-route/%s/deliver' % r['saved_id'], dict(request_id=uid(), device_id=t['device_id'], blob_sha256=r['blob_sha256']))
        self.assertEqual((st, j['code']), (403, 'profile_mismatch'))
        o = self.by['V2 owner artifact']
        st, j, _ = self.L.own('POST', 'route/%s/%d/deliver' % (o['route_id'], o['revision']), dict(request_id=uid(), device_id=t['device_id'], blob_sha256=o['blob_sha256']))
        self.assertEqual((st, j['code']), (403, 'profile_mismatch'))
        st, j, _ = self.L.req('tls', 'GET', '/api/nav/v2/delivery', headers=self.L.bearer(t['token']))
        self.assertIsNone(j['delivery'])

    def test_archive_restore_v2_saved_with_cas(self):
        r = self.by['V2 saved alias']
        base = 'saved-route/%s/archive' % r['saved_id']
        st, j, _ = self.L.own('POST', base, dict(request_id=uid(), expected_meta_version=r['meta_version'] + 3, archived=True))
        self.assertEqual((st, j['code']), (409, 'stale_saved_version'))
        st, j, _ = self.L.own('POST', base, dict(request_id=uid(), expected_meta_version=r['meta_version'], archived=True))
        self.assertEqual(st, 200, j)
        a = next(x for x in self.L.library()['rows'] if x['key'] == r['key'])
        self.assertEqual((a['section'], a['archived'], a['meta_version']), ('archive', True, r['meta_version'] + 1))
        self.assertEqual((a['can']['restore'], a['can']['archive']), (True, False))
        st, data, _ = self.L.own('GET', '/' + a['blob_url'])
        self.assertEqual((st, sha(data)), (200, r['blob_sha256']), 'archived exact blob stays readable')
        st, j, _ = self.L.own('POST', base, dict(request_id=uid(), expected_meta_version=a['meta_version'], archived=False))
        self.assertEqual(st, 200, j)
        b = next(x for x in self.L.library()['rows'] if x['key'] == r['key'])
        self.assertEqual((b['section'], b['meta_version']), ('saved', r['meta_version'] + 2))

    def test_archive_restore_v2_owner_artifact(self):
        r = self.by['V2 owner artifact']
        st, j, _ = self.L.own('POST', 'archive', dict(request_id=uid(), route_id=r['route_id'], expected_head=r['revision'], archived=True))
        self.assertEqual(st, 200, j)
        a = next(x for x in self.L.library()['rows'] if x['key'] == r['key'])
        self.assertEqual((a['section'], a['can']['restore']), ('archive', True))
        st, j, _ = self.L.own('POST', 'archive', dict(request_id=uid(), route_id=r['route_id'], expected_head=r['revision'], archived=False))
        self.assertEqual(st, 200, j)
        self.assertEqual(next(x for x in self.L.library()['rows'] if x['key'] == r['key'])['section'], 'saved')

    def test_a_sent_saved_route_cannot_be_archived_until_settled(self):
        r = self.by['V2 saved alias']
        a = self.L.info['tabletA']
        self.L.own('POST', 'saved-route/%s/deliver' % r['saved_id'], dict(request_id=uid(), device_id=a['device_id'], blob_sha256=r['blob_sha256']))
        cur = next(x for x in self.L.library()['rows'] if x['key'] == r['key'])
        self.assertFalse(cur['can']['archive'])
        st, j, _ = self.L.own('POST', 'saved-route/%s/archive' % r['saved_id'], dict(request_id=uid(), expected_meta_version=cur['meta_version'], archived=True))
        self.assertEqual((st, j['code']), (409, 'referenced'), 'backend stays the final guard')

    def routes_hash(self):
        d = self.L.info['routes_dir']
        out = {}
        for n in sorted(os.listdir(d)):
            with open(os.path.join(d, n), 'rb') as f:
                out[n] = sha(f.read())
        return out

    def test_promote_then_capture_keeps_originals_and_counts_as_saved(self):
        """F04: explicit keep (library_user_saved) + capture: original JSON/NTR bytes untouched, category saved, no duplicate."""
        rid = self.L.info['ids']['unknown']
        row = self.rows['legacy:%d' % rid]
        before = self.routes_hash()
        st, j, _ = self.L.req('page', 'POST', '/api/nav/library/promote', dict(id=rid, version=row['version'], library_meta_version=row['library_meta_version']))
        self.assertEqual(st, 200, j)
        k = next(x for x in self.L.library()['rows'] if x['key'] == row['key'])
        self.assertTrue(k['effective_saved'])
        self.assertEqual((k['section'], k['library_meta_version']), ('saved', row['library_meta_version'] + 1))
        self.assertFalse(k['zapisana'], 'the ORIGINAL flag is not rewritten')
        st, c1, _ = self.L.own('POST', 'capture', dict(request_id=uid(), legacy_id=rid))
        self.assertEqual(st, 200, c1)
        st, c2, _ = self.L.own('POST', 'capture', dict(request_id=uid(), legacy_id=rid))
        self.assertEqual((st, c2['route_id'], c2['revision']), (200, c1['route_id'], c1['revision']), 'no duplicate revision')
        lib = self.L.library()
        saved_routes = [x for x in lib['sections']['saved'] if x['route_id'] == c1['route_id']]
        self.assertEqual(len(saved_routes), 1, 'the captured route is categorised saved (effective_saved), once')
        self.assertEqual(len([x for x in lib['rows'] if x.get('route_id') == c1['route_id']]), 0, 'exact capture is deduplicated against the legacy row')
        k = next(x for x in lib['rows'] if x['key'] == row['key'])
        self.assertEqual((k['section'], k['link_state'], k['library_meta_version']), ('saved', 'exact', row['library_meta_version'] + 1))
        after = self.routes_hash()
        for name, digest in before.items():
            if name.startswith('%d.' % rid):
                self.assertEqual(after[name], digest, 'original %s unchanged' % name)

    def test_capture_of_explicitly_kept_route_is_saved_not_review(self):
        rid = self.L.info['ids']['kept_src']
        st, c, _ = self.L.own('POST', 'capture', dict(request_id=uid(), legacy_id=rid))
        self.assertEqual(st, 200, c)
        lib = self.L.library()
        self.assertEqual([x['route_id'] for x in lib['sections']['saved'] if x['route_id'] == c['route_id']], [c['route_id']])
        self.assertEqual([x for x in lib['sections']['review'] if x['route_id'] == c['route_id']], [])

    def test_legacy_archive_restore_through_legacy_endpoint_updates_projection(self):
        rid = self.L.info['ids']['unknown']
        row = self.rows['legacy:%d' % rid]
        st, j, _ = self.L.req('page', 'POST', '/api/nav/library/archive', dict(id=rid, version=row['version'], library_meta_version=row['library_meta_version'], archived=True))
        self.assertEqual(st, 200, j)
        k = next(x for x in self.L.library()['rows'] if x['key'] == row['key'])
        self.assertEqual((k['section'], k['can']['restore'], k['library_meta_version']), ('archive', True, row['library_meta_version'] + 1))
        st, j, _ = self.L.req('page', 'POST', '/api/nav/library/archive', dict(id=rid, version=row['version'], library_meta_version=k['library_meta_version'], archived=False))
        self.assertEqual(st, 200, j)
        self.assertEqual(next(x for x in self.L.library()['rows'] if x['key'] == row['key'])['section'], 'review')


if __name__ == '__main__':
    unittest.main()
