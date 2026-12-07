/* Executes the actual routesCard implementation (nav.js) using a minimal DOM double.
   R8.2.1: the data is NOT a hand-written mock of the contract. Every successful library/legacy payload comes from the REAL
   Integration.library() / Nav.library_routes() (tests/r821_env.py dump, synthetic scenario). Mocks are used ONLY for
   transport errors (401/403/503, timeouts, malformed schema) and for deferred (late) responses.
   Not a browser layout test: that is tests/test_r821_library_chromium.cjs against a real listener. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { execFileSync } = require('node:child_process');
const { webcrypto } = require('node:crypto');

const ROOT = path.join(__dirname, '..');
const js = fs.readFileSync(path.join(ROOT, 'nt1100_jazdy/www/nav.js'), 'utf8');
const start = js.indexOf('/* ---- R8.2.1 helpers: odblokowanie');
assert.ok(start >= 0, 'R8.2.1 helper region present');
assert.ok(js.indexOf('function routesCard(V)') > start);
const end = js.indexOf('// arkusz akcji', start);
assert.ok(end > start);
const code = js.slice(start, end);
// the unlock code must not touch any persistent/visible channel
for (const banned of ['localStorage', 'sessionStorage', 'location.', 'document.cookie', 'console.', 'history.']) assert.ok(!code.includes(banned), 'banned token in routesCard code: ' + banned);
// the unified view must be built from `rows`, never from schema-2 `sections`
assert.ok(!/U\.sections|OWN\.lib\.sections/.test(code), 'frontend must not read schema-2 sections');
assert.ok(/U\.rows/.test(code), 'frontend reads rows');

const FX = JSON.parse(execFileSync('python3', ['-I', path.join(ROOT, 'tests/r821_env.py'), 'dump'], { cwd: ROOT, encoding: 'utf8', maxBuffer: 64 << 20 }));
const LIB = FX.library, LEG = FX.legacy_view, SECRET = 'S'.repeat(43);
const clone = x => JSON.parse(JSON.stringify(x));
assert.equal(LIB.schema, 2);
assert.ok(LIB.rows.length > 20, 'real scenario');

class Element {
  constructor(tag, cls, text) { this.tag = tag; this.cls = cls; this.text = text || ''; this.children = []; this.style = {}; this.handlers = {}; this.open = false; this.value = ''; }
  append(...nodes) { this.children.push(...nodes); }
  set textContent(text) { this.text = text; this.children = []; }
  addEventListener(event, fn) { this.handlers[event] = fn; }
}
const el = (...args) => new Element(...args);
const elements = n => [n, ...(n.children || []).filter(x => typeof x === 'object').flatMap(elements)];
const tick = () => new Promise(r => setImmediate(r));
const resp = (status, json, buf) => ({ ok: status >= 200 && status < 300, status, json: async () => json, arrayBuffer: async () => buf });
const b64 = s => { const b = Buffer.from(s, 'base64'); return b.buffer.slice(b.byteOffset, b.byteOffset + b.length); };

function make(over = {}, dataOver = {}) {
  const data = Object.assign(clone(LEG), dataOver);
  const root = el('div');
  const calls = { fetch: [], post: [], toasts: [], shown: [], sheets: [], J: 0 };
  const ctx = {
    NV: { data }, root, el, devStatus: () => null, dur: String, when: String, VN: String, devList: () => [], ib: () => el('button', 'more'), ICO: {},
    actSheet: (name, a) => { calls.sheets.push(name); ctx.actions = a; }, post: async (p, b) => { calls.post.push({ path: p, body: b }); return {}; },
    J: async () => { calls.J++; return ctx.NV.data; }, toast: e => calls.toasts.push(e),
    sheet: () => {}, showRoute: r => calls.shown.push(r), pickDev: cb => cb(null), simulate: () => {}, startDrive: async () => {}, shareGpx: async () => {},
    crypto: webcrypto, fetch: async (url, o) => { calls.fetch.push({ url, o }); return ctx.fetchImpl(url, o); }, fetchImpl: async () => { throw new Error('no network in this scenario'); },
    TextEncoder, DataView, Uint8Array, ArrayBuffer, Promise, Array, String, Number, Math, JSON, Error, Set, Object, ...over,
  };
  vm.createContext(ctx);
  vm.runInContext(code + '\nroutesCard(root)', ctx);
  return { ctx, root, calls, names: () => elements(root).map(n => n.text), data };
}
const rowEl = (t, key) => elements(t.root).find(n => n.cls === 'nrt' && n.key === key);
const openAll = t => { for (const g of elements(t.root).filter(n => n.tag === 'details')) { g.open = true; g.handlers.toggle(); } };
const unlockBtn = t => elements(t.root).find(n => n.tag === 'button' && n.text === 'Odblokuj zapisy v2');
async function unlock(t, impl) {
  t.ctx.fetchImpl = impl || (async url => url === 'api/nav/p1/library' ? resp(200, clone(LIB)) : resp(404, { ok: false }));
  const input = elements(t.root).find(n => n.tag === 'input'); input.value = SECRET; unlockBtn(t).onclick(); await tick(); await tick(); await tick();
}
const moreOf = (t, key) => { const r = rowEl(t, key); assert.ok(r, 'row ' + key); return elements(r).find(n => n.cls === 'more'); };
const actions = (t, key) => { moreOf(t, key).onclick(); return t.ctx.actions; };
const rowByName = name => LIB.rows.find(r => r.name === name);

(async () => {
  /* ---- locked: legacy view from the ONE legacy projection (d.library), no v2 data, nothing fetched ---- */
  {
    const t = make(); const { names } = t;
    for (const n of ['Legacy saved', 'Legacy kept', 'Legacy active']) assert.ok(names().includes(n), n);
    for (const hidden of ['Legacy unknown', 'Technical 00', 'Legacy archived', 'V2 saved alias', 'V2 owner artifact']) assert.ok(!names().includes(hidden), 'collapsed/hidden: ' + hidden);
    assert.ok(names().some(n => n.includes('Zapisy v2 wymagają autoryzacji')));
    assert.equal(t.calls.fetch.length, 0, 'no owner request before unlock');
    const labels = elements(t.root).filter(n => n.tag === 'summary').map(n => n.text);
    assert.ok(labels.includes('Techniczne (11)'), JSON.stringify(labels));
    const review = elements(t.root).find(n => n.tag === 'details' && n.children[0].text.startsWith('Starsze')); review.open = true; review.handlers.toggle();
    assert.ok(names().includes('Legacy unknown')); review.handlers.toggle(); assert.equal(names().filter(n => n === 'Legacy unknown').length, 1);
    // legacy actions come from the real row state: the active route offers no archive, a plain one does, kept/saved offer no second keep
    const acts = key => actions(t, key).map(a => a[0]);
    const idsx = FX.ids;
    assert.ok(!acts('legacy:' + idsx.active).includes('Archiwizuj (bez kasowania)'), 'active route: no archive suggested');
    assert.ok(acts('legacy:' + idsx.active).includes('Zachowaj w Moich trasach'));
    assert.ok(acts('legacy:' + idsx.saved).every(a => !a.startsWith('Zachowaj') && !a.startsWith('Archiwizuj')), JSON.stringify(acts('legacy:' + idsx.saved)));
    assert.ok(acts('legacy:' + idsx.kept_src).includes('Archiwizuj (bez kasowania)'));
    assert.ok(!acts('legacy:' + idsx.kept_src).some(a => a.startsWith('Zachowaj')), 'explicitly kept row has nothing to keep');
    assert.ok(!acts('legacy:' + idsx.kept_src).includes('Usuń trasę'));
    openAll(t);
    assert.ok(acts('legacy:' + idsx.archived).includes('Przywróć z archiwum'));
    // legacy archive of a kept row sends both CAS values read from the real row
    const kept = LEG.library.sections.saved.find(r => r.id === idsx.kept_src);
    await actions(t, 'legacy:' + idsx.kept_src).find(a => a[0] === 'Archiwizuj (bez kasowania)')[1](); await tick();
    const p = t.calls.post.at(-1);
    assert.deepEqual(clone(p), { path: 'api/nav/library/archive', body: { id: kept.id, version: kept.version, library_meta_version: kept.library_meta_version, archived: true } });
    assert.ok(t.calls.J >= 1, 'legacy projection reloaded after the operation');
    // promote with the real versions
    openAll(t);
    await actions(t, 'legacy:' + idsx.unknown).find(a => a[0] === 'Zachowaj w Moich trasach')[1](); await tick();
    const u = LEG.library.sections.review.find(r => r.id === idsx.unknown);
    assert.deepEqual(clone(t.calls.post.at(-1)), { path: 'api/nav/library/promote', body: { id: u.id, version: u.version, library_meta_version: u.library_meta_version } });
    // old backend without library
    const old = make({}, { library: undefined }); assert.ok(old.names().some(n => n.includes('zgodnego backendu'))); assert.ok(!old.names().includes('Legacy unknown'));
  }

  /* ---- unlock with the REAL schema-2 response: rows only, grouped by section, no duplicates ---- */
  {
    const t = make(); const { ctx, root, names } = t;
    const input = elements(root).find(n => n.tag === 'input'); assert.equal(input.type, 'password'); assert.equal(input.autocomplete, 'off');
    ctx.fetchImpl = async () => resp(200, clone(LIB));
    input.value = SECRET; unlockBtn(t).onclick(); await tick(); await tick();
    assert.equal(input.value, '', 'input is cleared immediately');
    const f = t.calls.fetch[0]; assert.equal(f.url, 'api/nav/p1/library'); assert.equal(f.o.headers['X-Apex-Owner'], SECRET); assert.equal(f.o.method, 'GET'); assert.equal(f.o.redirect, 'error'); assert.equal(f.o.cache, 'no-store');
    assert.ok(!f.url.includes(SECRET)); assert.ok(names().some(n => n.includes('Zapisy v2 odblokowane')));
    assert.ok(!names().some(n => n.includes(SECRET)), 'secret is not rendered');
    assert.ok(!elements(root).some(n => n.tag === 'input'), 'no key field while unlocked');
    openAll(t);
    const keys = elements(root).filter(n => n.cls === 'nrt').map(n => n.key).filter(k => k && !k.startsWith('v2-ride:') && !k.startsWith('legacy-session:'));
    const expected = LIB.rows.map(r => r.key);
    assert.deepEqual([...keys].sort(), [...expected].sort(), 'each row rendered exactly once, nothing else');
    assert.equal(new Set(keys).size, keys.length);
    for (const once of ['Legacy saved', 'Legacy exact capture', 'V2 saved alias', 'V2 owner artifact']) assert.equal(names().filter(n => n === once).length, 1, once);
    assert.ok(!names().includes('Test profile route'), 'test profile never rendered');
    // groups come from `section`, with the counters of the real response
    const labels = elements(root).filter(n => n.tag === 'summary').map(n => n.text);
    for (const [sec, label] of [['in_use', 'W użyciu / powiązane'], ['review', 'Starsze – do przejrzenia'], ['technical', 'Techniczne'], ['archive', 'Archiwum']]) assert.ok(labels.includes(label + ' (' + LIB.counts[sec] + ')'), label + ' ' + JSON.stringify(labels));
    assert.ok(labels.includes('Historia jazd (' + LIB.history.length + ')'));
    assert.equal(LIB.counts.technical, 11);
    // a row sits in the group of ITS section
    const group = key => elements(root).find(n => n.tag === 'details' && elements(n).some(x => x.key === key)).children[0].text;
    assert.ok(group('legacy:' + FX.ids.stale).startsWith('Starsze'), 'stale ride is for review');
    assert.ok(group('legacy:' + FX.ids.archived).startsWith('Archiwum'));
    assert.ok(group('legacy:' + FX.ids.active).startsWith('W użyciu'));
    assert.ok(group(rowByName('V2 saved archived').key).startsWith('Archiwum'));
    assert.ok(group(LIB.rows.find(r => r.link_state === 'different_revision').key).startsWith('Starsze'), 'different revision stays visible');
    // the saved route that is also in use is a SAVED row marked in use (not a second row)
    const savedInUse = rowEl(t, 'legacy:' + FX.ids.saved); assert.ok(elements(savedInUse).some(n => String(n.text).startsWith('W użyciu')));
    assert.ok(!elements(root).some(n => n.tag === 'details' && n.children[0].text.startsWith('W użyciu') && elements(n).some(x => x.key === 'legacy:' + FX.ids.saved)));
    // lock wipes key and cache
    elements(root).find(n => n.text === 'Zablokuj zapisy v2').onclick();
    assert.ok(!names().includes('V2 saved alias')); assert.equal(vm.runInContext('OWN.key', ctx), ''); assert.equal(vm.runInContext('OWN.lib', ctx), null);
    assert.ok(names().includes('Legacy saved'), 'legacy view stays');
  }

  /* ---- v2 actions: real can/blob_url/devices; endpoints, CAS and request ids ---- */
  {
    const t = make(); const { ctx } = t; await unlock(t); openAll(t);
    ctx.fetchImpl = async url => url === 'api/nav/p1/library' ? resp(200, clone(LIB)) : resp(200, { ok: true });
    const sv = rowByName('V2 saved alias'), ow = rowByName('V2 owner artifact'), ar = rowByName('V2 saved archived');
    // archive v2_saved: owner saved-route endpoint with expected_meta_version
    await actions(t, sv.key).find(a => a[0] === 'Archiwizuj (bez kasowania)')[1](); await tick(); await tick();
    let c = t.calls.fetch.find(x => x.url === 'api/nav/p1/saved-route/' + sv.saved_id + '/archive'); assert.ok(c);
    let b = JSON.parse(c.o.body); assert.equal(b.expected_meta_version, sv.meta_version); assert.equal(b.archived, true); assert.match(b.request_id, /^[0-9a-f-]{36}$/); assert.equal(c.o.headers['X-Apex-Owner'], SECRET);
    assert.ok(!t.calls.post.some(p => p.path.includes('saved-route') || p.path.includes('p1')), 'no legacy endpoint for a v2 mutation');
    assert.ok(t.calls.fetch.filter(x => x.url === 'api/nav/p1/library').length >= 2, 'projection re-read (new meta_version) after the operation');
    // v2_owner archive
    openAll(t);
    await actions(t, ow.key).find(a => a[0] === 'Archiwizuj (bez kasowania)')[1](); await tick(); await tick();
    c = t.calls.fetch.find(x => x.url === 'api/nav/p1/archive'); b = JSON.parse(c.o.body);
    assert.deepEqual(Object.keys(b).sort(), ['archived', 'expected_head', 'request_id', 'route_id']); assert.equal(b.expected_head, ow.revision); assert.equal(b.route_id, ow.route_id);
    // restore
    openAll(t);
    await actions(t, ar.key).find(a => a[0] === 'Przywróć z archiwum')[1](); await tick(); await tick();
    c = t.calls.fetch.find(x => x.url === 'api/nav/p1/saved-route/' + ar.saved_id + '/archive' && JSON.parse(x.o.body).archived === false); assert.ok(c); b = JSON.parse(c.o.body); assert.equal(b.expected_meta_version, ar.meta_version);
    // send: device list from the server, exact blob SHA as CAS, correct endpoint per row kind
    openAll(t);
    const send = async row => { actions(t, row.key).find(a => a[0] === 'Wyślij do urządzenia…')[1](); assert.equal(t.calls.sheets.at(-1), 'Wyślij do'); const devs = t.ctx.actions; assert.deepEqual(devs.map(d => d[0]).filter(x => x !== 'Anuluj').sort(), LIB.devices.map(d => d.name).sort()); await devs.find(d => d[0] === 'Tablet B')[1](); await tick(); await tick(); };
    await send(sv);
    c = t.calls.fetch.filter(x => x.url === 'api/nav/p1/saved-route/' + sv.saved_id + '/deliver').at(-1); assert.ok(c); b = JSON.parse(c.o.body);
    assert.deepEqual(Object.keys(b).sort(), ['blob_sha256', 'device_id', 'request_id']); assert.equal(b.blob_sha256, sv.blob_sha256); assert.equal(b.device_id, LIB.devices.find(d => d.name === 'Tablet B').device_id);
    openAll(t);
    await send(ow);
    c = t.calls.fetch.find(x => x.url === 'api/nav/p1/route/' + ow.route_id + '/' + ow.revision + '/deliver'); assert.ok(c); b = JSON.parse(c.o.body); assert.equal(b.blob_sha256, ow.blob_sha256);
    assert.ok(t.calls.toasts.some(m => String(m).includes('Wysłano do: Tablet B')));
    // an archived row cannot be sent
    openAll(t);
    assert.ok(!actions(t, ar.key).some(a => a[0].startsWith('Wyślij')));
    // in-use v2 row (backend says can.archive=false) offers no archive
    const live = clone(LIB); const lr = live.rows.find(r => r.key === sv.key); lr.in_use = true; lr.can.archive = false;
    ctx.fetchImpl = async () => resp(200, live); await vm.runInContext('ownerLoad().then(()=>routesCard(null))', ctx); openAll(t);
    assert.ok(!actions(t, sv.key).some(a => a[0].startsWith('Archiwizuj')), 'no archive suggested for an in-use row');
    // a conflict from the server is shown, not swallowed, and the view is re-read
    ctx.fetchImpl = async url => url === 'api/nav/p1/library' ? resp(200, clone(LIB)) : resp(409, { ok: false, code: 'stale_saved_version' });
    await vm.runInContext('ownerLoad().then(()=>routesCard(null))', ctx); openAll(t);
    const n0 = t.calls.fetch.filter(x => x.url === 'api/nav/p1/library').length;
    await actions(t, ow.key).find(a => a[0] === 'Archiwizuj (bez kasowania)')[1](); await tick(); await tick();
    assert.ok(t.calls.toasts.some(m => String(m).includes('stale_saved_version')));
    assert.ok(t.calls.fetch.filter(x => x.url === 'api/nav/p1/library').length > n0, 're-read after the conflict');
  }

  /* ---- show: exact blob, hash and NTR layout validated before anything is drawn (REAL blobs of the real scenario) ---- */
  {
    const sv = rowByName('V2 saved alias'), good = b64(FX.blobs[sv.blob_url]);
    const t = make(); await unlock(t); openAll(t);
    t.ctx.fetchImpl = async url => url === 'api/nav/p1/library' ? resp(200, clone(LIB)) : resp(200, null, good);
    await actions(t, sv.key).find(a => a[0] === 'Pokaż na mapie')[1](); await tick(); await tick();
    assert.equal(t.calls.shown.length, 1); assert.ok(t.calls.shown[0].pts.length >= 3);
    const f = t.calls.fetch.at(-1); assert.equal(f.url, sv.blob_url); assert.equal(f.o.headers['X-Apex-Owner'], SECRET); assert.ok(!f.url.startsWith('http') && !f.url.startsWith('/'));
    const ow = rowByName('V2 owner artifact'); t.ctx.fetchImpl = async () => resp(200, null, b64(FX.blobs[ow.blob_url]));
    await actions(t, ow.key).find(a => a[0] === 'Pokaż na mapie')[1](); await tick(); await tick(); assert.equal(t.calls.shown.length, 2);
    // wrong bytes (hash mismatch) -> nothing is drawn
    t.ctx.fetchImpl = async () => resp(200, null, b64(FX.blobs[ow.blob_url]));
    await actions(t, sv.key).find(a => a[0] === 'Pokaż na mapie')[1](); await tick(); await tick();
    assert.equal(t.calls.shown.length, 2); assert.ok(t.calls.toasts.some(m => String(m).includes('skrót')));
    // truncated bytes with a MATCHING hash are still refused (layout check)
    const bytes = Buffer.from(good).subarray(0, good.byteLength - 3);
    const u = clone(LIB); u.rows.find(r => r.key === sv.key).blob_sha256 = require('node:crypto').createHash('sha256').update(bytes).digest('hex');
    t.ctx.fetchImpl = async url => url === 'api/nav/p1/library' ? resp(200, u) : resp(200, null, bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.length));
    await vm.runInContext('ownerLoad().then(()=>routesCard(null))', t.ctx); openAll(t);
    await actions(t, sv.key).find(a => a[0] === 'Pokaż na mapie')[1](); await tick(); await tick();
    assert.equal(t.calls.shown.length, 2); assert.ok(t.calls.toasts.some(m => String(m).includes('uszkodzona')));
    // the key changes while the blob is in flight -> the late bytes are never drawn
    const t2 = make(); await unlock(t2); openAll(t2); let release; const gate = new Promise(r => { release = r; });
    t2.ctx.fetchImpl = async url => { if (url === 'api/nav/p1/library') return resp(200, clone(LIB)); await gate; return resp(200, null, good); };
    const pending = actions(t2, sv.key).find(a => a[0] === 'Pokaż na mapie')[1](); await tick();
    elements(t2.root).find(n => n.text === 'Zablokuj zapisy v2').onclick(); release(); await pending; await tick();
    assert.equal(t2.calls.shown.length, 0, 'late blob after lock is not drawn');
  }

  /* ---- authorisation / failures: never leave stale v2 data (mocks only for transport errors) ---- */
  {
    const t = make(); await unlock(t);
    assert.ok(t.names().includes('V2 saved alias'));
    t.ctx.fetchImpl = async () => resp(403, { ok: false, code: 'owner_required' });
    await vm.runInContext('ownerLoad().then(()=>routesCard(null))', t.ctx);
    assert.ok(!t.names().includes('V2 saved alias'), 'no stale v2 cache after an authorisation error'); assert.ok(t.names().some(n => n.includes('Klucz nieprawidłowy')));
    assert.ok(t.names().includes('Legacy saved'), 'legacy view keeps working'); assert.ok(elements(t.root).some(n => n.tag === 'input'), 'asks for the key again'); assert.equal(vm.runInContext('OWN.key', t.ctx), '');
  }
  {
    // 401 while mutating: key and cache are dropped as well
    const t = make(); await unlock(t); openAll(t);
    t.ctx.fetchImpl = async () => resp(401, { ok: false });
    await actions(t, rowByName('V2 owner artifact').key).find(a => a[0] === 'Archiwizuj (bez kasowania)')[1](); await tick(); await tick();
    assert.equal(vm.runInContext('OWN.key', t.ctx), ''); assert.ok(!t.names().includes('V2 owner artifact'));
  }
  for (const [name, fx, expect] of [
    ['disabled', () => resp(503, { ok: false, code: 'v2_unavailable' }), 'wyłączone'],
    ['server error', () => resp(500, { ok: false }), 'Nie udało się'],
    ['old schema', () => resp(200, { ok: true, schema: 1, sections: {} }), 'schema 2'],
    ['network', () => { throw new Error('boom'); }, 'Nie udało się'],
    ['schema 2 without rows', () => resp(200, Object.assign(clone(LIB), { rows: undefined })), 'Niezgodny kontrakt'],
    ['schema 2 with sections only (old shape)', () => { const j = clone(LIB); delete j.rows; return resp(200, j); }, 'Niezgodny kontrakt'],
    ['duplicate keys', () => { const j = clone(LIB); j.rows.push(clone(j.rows[0])); return resp(200, j); }, 'Niezgodny kontrakt'],
    ['unknown section', () => { const j = clone(LIB); j.rows[0].section = 'whatever'; return resp(200, j); }, 'Niezgodny kontrakt'],
    ['unknown row kind', () => { const j = clone(LIB); j.rows[0].row_kind = 'x'; return resp(200, j); }, 'Niezgodny kontrakt'],
  ]) {
    const t = make(); await unlock(t, async () => fx());
    assert.ok(t.names().some(n => n.includes(expect)), name + ': ' + expect);
    for (const v2 of ['V2 saved alias', 'V2 owner artifact', 'V2 saved archived']) assert.ok(!t.names().includes(v2), name + ' must not show ' + v2);
    assert.ok(t.names().includes('Legacy saved'), name + ': legacy fallback from d.library');
    assert.ok(!t.names().some(n => String(n).includes(SECRET)));
  }
  {
    // partial: flagged, rows not hidden
    const t = make(); await unlock(t, async () => resp(200, Object.assign(clone(LIB), { partial: true, projection_status: 'partial' })));
    assert.ok(t.names().some(n => n.includes('Widok częściowy'))); assert.ok(t.names().includes('V2 saved alias'));
  }

  /* ---- late responses never unlock the panel or restore a cache (generation + owner scope) ---- */
  {
    const t = make(); let release; const gate = new Promise(r => { release = r; });
    t.ctx.fetchImpl = async () => { await gate; return resp(200, clone(LIB)); };
    const input = elements(t.root).find(n => n.tag === 'input'); input.value = SECRET; unlockBtn(t).onclick(); await tick();
    // lock (or any state change) while the first read is in flight
    vm.runInContext("ownerLock('locked')", t.ctx); vm.runInContext('routesCard(null)', t.ctx);
    release(); await tick(); await tick(); await tick(); vm.runInContext('routesCard(null)', t.ctx);
    assert.equal(vm.runInContext('OWN.key', t.ctx), ''); assert.equal(vm.runInContext('OWN.lib', t.ctx), null); assert.equal(vm.runInContext('OWN.status', t.ctx), 'locked');
    assert.ok(!t.names().includes('V2 saved alias'), 'late success did not unlock');
    assert.ok(t.names().some(n => n.includes('Zapisy v2 wymagają autoryzacji')));
  }
  {
    // new key while the old read is still in flight: the old response cannot overwrite the new state
    const t = make(); const gates = []; const impl = async () => { const g = {}; g.p = new Promise(r => { g.r = r; }); gates.push(g); await g.p; return g.res; };
    t.ctx.fetchImpl = impl;
    const input = elements(t.root).find(n => n.tag === 'input'); input.value = 'A'.repeat(43); unlockBtn(t).onclick(); await tick();
    vm.runInContext("ownerSetKey('" + 'B'.repeat(43) + "')", t.ctx); const second = vm.runInContext('ownerLoad()', t.ctx); await tick();
    assert.equal(gates.length, 2);
    gates[1].res = resp(403, { ok: false, code: 'owner_required' }); gates[1].r(); await second; await tick();
    assert.equal(vm.runInContext('OWN.status', t.ctx), 'denied');
    gates[0].res = resp(200, clone(LIB)); gates[0].r(); await tick(); await tick(); await tick();
    assert.equal(vm.runInContext('OWN.status', t.ctx), 'denied', 'late success of the previous key is ignored'); assert.equal(vm.runInContext('OWN.lib', t.ctx), null);
  }
  {
    // an error after a success invalidates the older read
    const t = make(); await unlock(t); assert.ok(vm.runInContext('OWN.lib', t.ctx));
    t.ctx.fetchImpl = async () => { throw new Error('offline'); }; await vm.runInContext('ownerLoad()', t.ctx);
    assert.equal(vm.runInContext('OWN.lib', t.ctx), null); assert.equal(vm.runInContext('OWN.status', t.ctx), 'error');
  }

  /* ---- no capability, no promise ---- */
  {
    const t = make(); const u = clone(LIB); const r = u.rows.find(x => x.name === 'V2 saved alias'); r.can = { show: false, send: false, archive: false, restore: false }; delete r.blob_url;
    await unlock(t, async () => resp(200, u)); openAll(t);
    const rr = rowEl(t, r.key); assert.ok(elements(rr).some(n => n.text === 'Tylko odczyt')); assert.ok(!elements(rr).some(n => n.cls === 'more'));
    // no normal device -> no send action even when the row could be sent
    const t2 = make(); const u2 = clone(LIB); u2.devices = []; await unlock(t2, async () => resp(200, u2)); openAll(t2);
    assert.ok(!actions(t2, 'v2-saved:' + rowByName('V2 saved alias').saved_id).some(a => a[0].startsWith('Wyślij')));
  }
  /* ---- legacy action while unlocked refreshes BOTH projections ---- */
  {
    const t = make(); await unlock(t); openAll(t); const n0 = t.calls.fetch.filter(x => x.url === 'api/nav/p1/library').length; const j0 = t.calls.J;
    const lrow = LIB.rows.find(r => r.row_kind === 'legacy' && r.can.archive);
    t.ctx.fetchImpl = async () => resp(200, clone(LIB));
    await actions(t, lrow.key).find(a => a[0] === 'Archiwizuj (bez kasowania)')[1](); await tick(); await tick();
    assert.equal(t.calls.post.at(-1).body.library_meta_version, lrow.library_meta_version); assert.equal(t.calls.post.at(-1).body.version, lrow.version);
    assert.ok(t.calls.J > j0, 'legacy list re-read'); assert.ok(t.calls.fetch.filter(x => x.url === 'api/nav/p1/library').length > n0, 'owner projection re-read');
  }
  console.log('LIBRARY_UI: PASS');
})().catch(e => { console.error(e); process.exitCode = 1; });
