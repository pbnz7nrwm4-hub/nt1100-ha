/* R8.2.1 F01/F02: Chromium against the REAL add-on listener (server.Page) and the REAL device listener (server.Ingest, TLS).
   Nothing under /api/ is intercepted: library, routes, archive, blob, deliver, promote all hit the real handlers.
   Only third-party hosts (map libraries/tiles) are replaced: Leaflet is served from tests/vendor, everything else is aborted.
   Runs the complete scenario of tests/r821_env.py once per viewport (desktop + mobile), on a fresh server each.
   Evidence: PNG screenshots in $R821_SHOTS (default: a temp dir printed at the end). Browser: playwright chromium. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const https = require('node:https');
const crypto = require('node:crypto');
const { spawn } = require('node:child_process');
let chromium;
for (const m of [process.env.PLAYWRIGHT_MODULE, 'playwright', '/opt/node-tools/node_modules/playwright']) { if (!m) continue; try { ({ chromium } = require(m)); break; } catch (e) { /* next */ } }
if (!chromium) { console.error('playwright is required (no skip)'); process.exit(2); }

const ROOT = path.join(__dirname, '..');
const SHOTS = process.env.R821_SHOTS || fs.mkdtempSync(path.join(os.tmpdir(), 'r821-shots-'));
fs.mkdirSync(SHOTS, { recursive: true });
const LEAF = path.join(__dirname, 'vendor/leaflet');
let checks = 0;
const ok = (c, msg) => { checks++; assert.ok(c, msg); };
const eq = (a, b, msg) => { checks++; assert.deepEqual(a, b, msg); };
const sha = b => crypto.createHash('sha256').update(b).digest('hex');
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function startServer() {
  const p = spawn('python3', ['-I', path.join(ROOT, 'tests/r821_env.py'), 'serve'], { cwd: ROOT, env: Object.assign({}, process.env, { PYTHONDONTWRITEBYTECODE: '1' }) });
  let err = ''; p.stderr.on('data', d => { err += d; });
  const info = await new Promise((res, rej) => { let buf = ''; p.stdout.on('data', d => { buf += d; const i = buf.indexOf('\n'); if (i >= 0) { try { res(JSON.parse(buf.slice(0, i))); } catch (e) { rej(e); } } }); p.on('exit', c => rej(new Error('server exited ' + c + ' ' + err))); });
  return { p, info, stderr: () => err, stop: async () => { p.stdin.end(); await new Promise(r => p.once('exit', r)); } };
}
const pageUrl = info => 'http://127.0.0.1:' + info.page;
async function owner(info, method, p, body, key) {
  const r = await fetch(pageUrl(info) + p, { method, headers: Object.assign({ 'X-Apex-Owner': key === undefined ? info.owner : key }, body ? { 'Content-Type': 'application/json' } : {}), body: body ? JSON.stringify(body) : undefined });
  const buf = Buffer.from(await r.arrayBuffer()); let json = null; try { json = JSON.parse(buf.toString()); } catch (e) { /* binary */ }
  return { status: r.status, json, buf, headers: r.headers };
}
function device(info, p, token) {
  return new Promise((res, rej) => {
    const rq = https.request({ host: 'localhost', port: info.ingest_tls, path: p, ca: fs.readFileSync(info.cert), headers: { Authorization: 'Bearer ' + token } }, r => { const c = []; r.on('data', d => c.push(d)); r.on('end', () => { const buf = Buffer.concat(c); let json = null; try { json = JSON.parse(buf.toString()); } catch (e) { /* */ } res({ status: r.statusCode, json, buf }); }); });
    rq.on('error', rej); rq.end();
  });
}
const library = async info => { const r = await owner(info, 'GET', '/api/nav/p1/library'); eq(r.status, 200, 'library 200'); return r.json; };

async function scenario(browser, name, viewport) {
  const S = await startServer(); const info = S.info; const KEY = info.owner;
  const ctx = await browser.newContext({ viewport, deviceScaleFactor: 1, isMobile: name === 'mobile', hasTouch: name === 'mobile' });
  const page = await ctx.newPage(); const errs = [], reqs = [], intercepted = [];
  page.on('pageerror', e => errs.push(String(e)));
  page.on('console', m => { if (m.type() === 'error' && !/Failed to load resource|net::ERR/i.test(m.text())) errs.push(m.text()); });
  page.on('request', r => { const u = new URL(r.url()); if (u.hostname === '127.0.0.1') reqs.push({ m: r.method(), p: u.pathname, h: r.headers() }); });
  // Po każdej akcji strona dociąga bibliotekę i rysuje listę od nowa, ze zwiniętymi grupami. Czekamy, aż skończy, a nie stały czas:
  // na wolnym komputerze lista rysowała się po rozwinięciu grup i kliknięcie nie miało w co trafić.
  let pending = 0, last = 0; const mine = r => new URL(r.url()).pathname.startsWith('/api/nav/') && new URL(r.url()).hostname === '127.0.0.1';
  page.on('request', r => { if (mine(r)) pending++; });
  for (const e of ['requestfinished', 'requestfailed']) page.on(e, r => { if (mine(r)) { pending--; last = Date.now(); } });
  const settled = async () => { for (const end = Date.now() + 15000; Date.now() < end && (pending > 0 || Date.now() - last < 200);) await sleep(25); };
  // ONLY third-party hosts are replaced; no /api/ route is ever registered (asserted below via apiRoutes)
  await page.route(u => u.hostname !== '127.0.0.1', async r => {
    const u = r.request().url(); intercepted.push(u);
    if (/leaflet\.min\.css/.test(u)) return r.fulfill({ status: 200, contentType: 'text/css', body: fs.readFileSync(path.join(LEAF, 'leaflet.css')) });
    if (/leaflet\.min\.js/.test(u)) return r.fulfill({ status: 200, contentType: 'application/javascript', body: fs.readFileSync(path.join(LEAF, 'leaflet.js')) });
    return r.abort();
  });
  const shot = async n => { await page.screenshot({ path: path.join(SHOTS, name + '-' + n + '.png'), fullPage: false }); };
  const card = () => page.locator('.card', { hasText: 'Zapisane trasy' }).first();
  const rowL = key => page.locator('[data-key="' + key + '"]');
  const openGroups = async () => { await settled(); await page.evaluate(() => { for (const g of document.querySelectorAll('details.ngrp')) { if (!g.open) g.open = true; g.dispatchEvent(new Event('toggle')); } }); await sleep(150); };
  const act = async (key, label) => { await rowL(key).locator('button[aria-label="więcej"]').click(); await page.locator('.npick .opt', { hasText: label }).first().click(); };
  const actions = async key => { await rowL(key).locator('button[aria-label="więcej"]').click(); const t = await page.locator('.npick .opt').allInnerTexts(); await page.locator('.npick button', { hasText: 'Anuluj' }).click(); return t; };
  const unlock = async k => { const inp = page.locator('input[name="apex-owner-key"]'); await inp.fill(k); const w = page.waitForResponse(r => r.url().endsWith('/api/nav/p1/library')); await page.getByText('Odblokuj zapisy v2').click(); const r = await w; await settled(); return r; };

  await page.goto(pageUrl(info) + '/'); await sleep(1200);
  await page.getByText('Trasy', { exact: true }).last().click(); await sleep(400);
  await page.getByText('Moje trasy', { exact: true }).click(); await sleep(600);

  /* ---- zablokowany: tylko legacy, nic z v2, brak odczytu właściciela */
  let txt = await card().innerText();
  ok(txt.includes('Zapisy v2 wymagają autoryzacji'), name + ' locked message');
  for (const n of ['Legacy saved', 'Legacy kept', 'Legacy active']) ok(txt.includes(n), name + ' locked legacy ' + n);
  for (const n of ['V2 saved alias', 'V2 owner artifact', 'Test profile route']) ok(!txt.includes(n), name + ' locked hides ' + n);
  ok(!reqs.some(r => r.p === '/api/nav/p1/library'), name + ' no owner read before unlock');
  await shot('1-locked');

  /* ---- odrzucenie obcych: zły klucz w przeglądarce, zero v2 */
  const bad = await unlock('x'.repeat(43)); eq(bad.status(), 403, name + ' wrong key 403'); await sleep(300);
  txt = await card().innerText(); ok(txt.includes('Klucz nieprawidłowy'), name + ' denied message'); ok(!txt.includes('V2 saved alias'), name + ' no v2 after denial'); ok(txt.includes('Legacy saved'), name + ' legacy after denial');

  /* ---- odblokowany: prawdziwa odpowiedź Integration.library przez prawdziwy listener */
  const resp = await unlock(KEY); eq(resp.status(), 200, name + ' unlock 200'); ok(resp.request().headers()['x-apex-owner'] === KEY, name + ' owner header sent'); await sleep(400);
  const lib = await resp.json(); eq(lib.schema, 2, 'schema'); ok(Array.isArray(lib.rows) && lib.rows.length > 20, 'rows from the real backend');
  txt = await card().innerText(); ok(txt.includes('Zapisy v2 odblokowane'), name + ' unlocked message');
  await openGroups();
  const domKeys = await page.evaluate(() => [...document.querySelectorAll('[data-key]')].map(e => e.getAttribute('data-key')).filter(k => !/^(v2-ride|legacy-session):/.test(k)));
  eq([...domKeys].sort(), lib.rows.map(r => r.key).sort(), name + ' every row exactly once (legacy, v2 saved, v2 owner)');
  eq(new Set(domKeys).size, domKeys.length, name + ' no duplicates');
  txt = await card().innerText();
  for (const n of ['Test profile route', 'Synthetic test device']) ok(!txt.includes(n), name + ' test profile hidden ' + n);
  const labels = await page.locator('details.ngrp > summary').allInnerTexts();
  ok(labels.includes('Techniczne (11)'), name + ' 11 technical ' + JSON.stringify(labels));
  ok(labels.some(l => l.startsWith('Archiwum (2)')), name + ' archive group');
  ok(txt.includes('Jazda bez sygnału'), name + ' stale ride flagged'); ok(txt.includes('inna rewizja niż legacy'), name + ' different revision visible');
  eq(domKeys.filter(k => k === 'legacy:' + info.ids.exact).length, 1, name + ' exact capture once'); ok(!domKeys.some(k => k.startsWith('v2-owner:') && lib.rows.find(r => r.key === k && r.legacy_id === info.ids.exact)), name + ' exact capture has no v2 twin');
  const storage = await page.evaluate(() => JSON.stringify([{ ...localStorage }, { ...sessionStorage }, document.cookie, location.href]));
  ok(!storage.includes(KEY), name + ' no secret in storage/cookie/URL');
  await shot('2-unlocked');

  /* ---- akcje na v2_saved: pokaż / archiwizuj / przywróć / wyślij */
  const sv = lib.rows.find(r => r.name === 'V2 saved alias'), ow = lib.rows.find(r => r.name === 'V2 owner artifact'), ar = lib.rows.find(r => r.name === 'V2 saved archived');
  let w = page.waitForResponse(r => r.url().endsWith(sv.blob_url)); await act(sv.key, 'Pokaż na mapie'); let r = await w;
  eq(r.status(), 200, name + ' show blob 200'); eq(r.headers()['x-blob-sha256'], sv.blob_sha256, name + ' show blob SHA header'); eq(sha(await r.body()), sv.blob_sha256, name + ' show blob bytes SHA');
  ok(!sv.blob_url.startsWith('http') && !sv.blob_url.startsWith('/'), 'blob url relative'); await sleep(500);
  ok((await page.locator('.leaflet-overlay-pane path').count()) > 0, name + ' route drawn from the exact blob'); await shot('3-show');
  ok(!(await actions(ar.key)).some(t => t.startsWith('Wyślij')), name + ' archived row offers no send');
  ok(!(await actions('legacy:' + info.ids.active)).some(t => t.startsWith('Archiwizuj')), name + ' active legacy route offers no archive');
  ok(!(await actions('legacy:' + info.ids.saved)).some(t => /Archiwizuj|Zachowaj/.test(t)), name + ' saved route in use offers no archive/keep');
  // archive -> new meta_version -> restore
  w = page.waitForResponse(r => r.url().endsWith('/saved-route/' + sv.saved_id + '/archive') && r.request().method() === 'POST'); await act(sv.key, 'Archiwizuj'); r = await w; eq(r.status(), 200, name + ' archive 200');
  eq(JSON.parse(r.request().postData()).expected_meta_version, sv.meta_version, name + ' CAS sent'); await sleep(500); await openGroups();
  let now = (await library(info)).rows.find(x => x.key === sv.key); eq([now.archived, now.section, now.meta_version], [true, 'archive', sv.meta_version + 1], name + ' archived on the server');
  eq(await rowL(sv.key).locator('xpath=ancestor::details[1]/summary').innerText(), 'Archiwum (' + (now ? (await library(info)).counts.archive : 0) + ')', name + ' row sits in the archive group');
  await shot('4-archived');
  w = page.waitForResponse(r => r.url().endsWith('/saved-route/' + sv.saved_id + '/archive') && r.request().method() === 'POST'); await act(sv.key, 'Przywróć'); r = await w; eq(r.status(), 200, name + ' restore 200'); await sleep(500);
  now = (await library(info)).rows.find(x => x.key === sv.key); eq([now.archived, now.section, now.meta_version], [false, 'saved', sv.meta_version + 2], name + ' restored, meta_version advanced');
  await openGroups();
  // send to a NORMAL device: exact blob arrives at exactly that device
  w = page.waitForResponse(r => r.url().endsWith('/saved-route/' + sv.saved_id + '/deliver')); await act(sv.key, 'Wyślij do urządzenia'); await page.locator('.npick .opt', { hasText: 'Tablet B' }).click(); r = await w;
  eq(r.status(), 200, name + ' deliver 200'); const dl = JSON.parse(r.request().postData()); eq([dl.device_id, dl.blob_sha256], [info.tabletB.device_id, sv.blob_sha256], name + ' deliver body'); await sleep(400);
  const d = await device(info, '/api/nav/v2/delivery', info.tabletB.token); eq([d.json.delivery.route_id, d.json.delivery.revision, d.json.delivery.blob_sha256], [sv.route_id, sv.revision, sv.blob_sha256], name + ' delivery at tabletB');
  const db = await device(info, '/api/nav/v2/delivery/' + d.json.delivery.delivery_id + '/blob', info.tabletB.token); eq(sha(db.buf), sv.blob_sha256, name + ' delivered bytes');
  eq((await device(info, '/api/nav/v2/delivery', info.tabletA.token)).json.delivery, null, name + ' other device untouched');
  await openGroups(); ok(!(await actions(sv.key)).some(t => t.startsWith('Archiwizuj')), name + ' pending delivery: archive not offered'); await shot('5-sent');
  // v2_owner artifact: show + archive + restore + send
  w = page.waitForResponse(r => r.url().endsWith(ow.blob_url)); await act(ow.key, 'Pokaż na mapie'); r = await w; eq(r.status(), 200, name + ' owner artifact blob'); eq(sha(await r.body()), ow.blob_sha256, name + ' owner artifact bytes');
  w = page.waitForResponse(r => r.url().endsWith('/api/nav/p1/archive')); await act(ow.key, 'Archiwizuj'); r = await w; eq(r.status(), 200, name + ' owner archive'); await sleep(400); await openGroups();
  w = page.waitForResponse(r => r.url().endsWith('/api/nav/p1/archive')); await act(ow.key, 'Przywróć'); r = await w; eq(r.status(), 200, name + ' owner restore'); await sleep(400); await openGroups();
  w = page.waitForResponse(r => r.url().endsWith('/deliver')); await act(ow.key, 'Wyślij do urządzenia'); await page.locator('.npick .opt', { hasText: 'Tablet A' }).click(); r = await w; eq(r.status(), 200, name + ' owner artifact deliver');
  const da = await device(info, '/api/nav/v2/delivery', info.tabletA.token); eq([da.json.delivery.route_id, da.json.delivery.blob_sha256], [ow.route_id, ow.blob_sha256], name + ' artifact delivered to tabletA');
  // the device list offered by the UI is exactly the active normal devices
  await openGroups(); await rowL(ow.key).locator('button[aria-label="więcej"]').click(); await page.locator('.npick .opt', { hasText: 'Wyślij do urządzenia' }).click();
  eq((await page.locator('.npick .opt').allInnerTexts()).sort(), ['Tablet A', 'Tablet B'], name + ' only normal devices offered'); await page.locator('.npick button', { hasText: 'Anuluj' }).click();
  // restore from the archive group (v2_saved archived at start)
  await openGroups(); w = page.waitForResponse(r => r.url().endsWith('/saved-route/' + ar.saved_id + '/archive')); await act(ar.key, 'Przywróć'); r = await w; eq(r.status(), 200, name + ' restore archived alias'); await sleep(400);
  eq((await library(info)).rows.find(x => x.key === ar.key).section, 'saved', name + ' alias restored on the server');

  /* ---- legacy: zachowaj (promote), archiwizuj, przywróć, wyślij — przez prawdziwe endpointy legacy */
  await openGroups(); const unk = lib.rows.find(x => x.key === 'legacy:' + info.ids.unknown);
  w = page.waitForResponse(r => r.url().endsWith('/api/nav/library/promote')); await act(unk.key, 'Zachowaj'); r = await w; eq(r.status(), 200, name + ' promote 200');
  eq(JSON.parse(r.request().postData()), { id: unk.id, version: unk.version, library_meta_version: unk.library_meta_version }, name + ' promote CAS'); await sleep(600);
  let lib2 = await library(info); let u2 = lib2.rows.find(x => x.key === unk.key); eq([u2.section, u2.effective_saved, u2.library_meta_version, u2.zapisana], ['saved', true, unk.library_meta_version + 1, false], name + ' promoted: saved, original flag untouched');
  await openGroups(); ok(!(await actions(unk.key)).some(t => t.startsWith('Zachowaj')), name + ' no second keep');
  // capture of the promoted route: category saved, exact, no duplicate row
  const cap = await owner(info, 'POST', '/api/nav/p1/capture', { request_id: crypto.randomUUID(), legacy_id: unk.id }); eq(cap.status, 200, name + ' capture promoted');
  lib2 = await library(info); eq(lib2.rows.filter(x => x.route_id === cap.json.route_id).length, 0, name + ' exact capture of promoted is not duplicated'); eq(lib2.sections.saved.filter(x => x.route_id === cap.json.route_id).length, 1, name + ' captured as saved');
  w = page.waitForResponse(r => r.url().endsWith('/api/nav/library/archive')); await act(unk.key, 'Archiwizuj'); r = await w; eq(r.status(), 200, name + ' legacy archive'); await sleep(600); await openGroups();
  u2 = (await library(info)).rows.find(x => x.key === unk.key); eq([u2.section, u2.archived], ['archive', true], name + ' legacy archived on the server'); await shot('6-legacy-archived');
  w = page.waitForResponse(r => r.url().endsWith('/api/nav/library/archive')); await act(unk.key, 'Przywróć'); r = await w; eq(r.status(), 200, name + ' legacy restore'); await sleep(600);
  eq((await library(info)).rows.find(x => x.key === unk.key).section, 'saved', name + ' legacy restored');
  // legacy send to a bound device (legacy ping name) goes through the real /api/nav/current + capture
  await openGroups(); const ls = 'legacy:' + info.ids.diff;
  w = page.waitForResponse(r => r.url().endsWith('/api/nav/current')); await rowL(ls).locator('button', { hasText: 'Wyślij' }).click(); await page.locator('.npick .opt', { hasText: 'Tablet A' }).click(); r = await w; eq(r.status(), 200, name + ' legacy send');
  await sleep(500);

  /* ---- blokada: v2 znika, legacy zostaje; po ponownym odblokowaniu wraca */
  await page.getByText('Zablokuj zapisy v2').click(); await sleep(300); txt = await card().innerText();
  ok(!txt.includes('V2 saved alias') && !txt.includes('V2 owner artifact'), name + ' lock hides v2'); ok(txt.includes('Legacy saved') && txt.includes('Legacy kept'), name + ' legacy visible after lock'); ok(txt.includes('Zapisy v2 wymagają autoryzacji'), name + ' locked message again'); await shot('7-locked-again');
  const again = await unlock(KEY); eq(again.status(), 200, name + ' unlock again'); await sleep(400); ok((await card().innerText()).includes('V2 saved alias'), name + ' v2 back after unlock');
  // reload = locked, secret gone
  await page.reload(); await sleep(1200); await page.getByText('Trasy', { exact: true }).last().click(); await sleep(300); await page.getByText('Moje trasy', { exact: true }).click(); await sleep(500);
  ok((await card().innerText()).includes('Zapisy v2 wymagają autoryzacji'), name + ' reload locks'); ok(!(await page.evaluate(() => JSON.stringify([{ ...localStorage }, { ...sessionStorage }, document.cookie, location.href]))).includes(KEY), name + ' secret not persisted');

  /* ---- obce / testowe: odrzucenia po stronie serwera (prawdziwe endpointy) */
  const tdev = info.test_device, trt = info.test_route;
  eq((await owner(info, 'GET', '/api/nav/p1/library', null, 'z'.repeat(43))).status, 403, name + ' foreign owner key: library');
  eq((await owner(info, 'GET', '/' + sv.blob_url, null, 'z'.repeat(43))).status, 403, name + ' foreign owner key: blob');
  eq((await owner(info, 'POST', '/api/nav/p1/saved-route/' + sv.saved_id + '/deliver', { request_id: crypto.randomUUID(), device_id: info.tabletA.device_id, blob_sha256: sv.blob_sha256 }, 'z'.repeat(43))).status, 403, name + ' foreign owner key: deliver');
  const resp2 = await fetch(pageUrl(info) + '/api/nav/p1/library', { headers: { Authorization: 'Bearer ' + info.tabletA.token } }); eq(resp2.status, 403, name + ' a device bearer is not an owner');
  const tp = await owner(info, 'POST', '/api/nav/p1/saved-route/' + sv.saved_id + '/deliver', { request_id: crypto.randomUUID(), device_id: tdev.device_id, blob_sha256: sv.blob_sha256 }); eq([tp.status, tp.json.code], [403, 'profile_mismatch'], name + ' normal artifact refused by the test device');
  const tp2 = await owner(info, 'POST', '/api/nav/p1/route/' + ow.route_id + '/' + ow.revision + '/deliver', { request_id: crypto.randomUUID(), device_id: tdev.device_id, blob_sha256: ow.blob_sha256 }); eq([tp2.status, tp2.json.code], [403, 'profile_mismatch'], name + ' normal route refused by the test device');
  eq((await device(info, '/api/nav/v2/delivery', tdev.token)).json.delivery, null, name + ' test device got nothing');
  eq((await owner(info, 'GET', '/api/nav/p1/route/' + trt.route_id + '/' + trt.revision + '/blob')).status, 404, name + ' test route blob hidden from the normal view');
  ok(!JSON.stringify(await library(info)).includes(trt.route_id), name + ' test route absent from the library');

  /* ---- sprawdzenie końcowe */
  ok(!errs.length, name + ' no page errors: ' + JSON.stringify(errs.slice(0, 3)));
  ok(!S.stderr().includes(KEY), name + ' secret not in server log');
  ok(!reqs.some(q => q.p.includes(KEY)), name + ' secret not in any URL');
  ok(intercepted.length > 0 && intercepted.every(u => new URL(u).hostname !== '127.0.0.1'), name + ' only third-party hosts were intercepted (' + intercepted.length + '), no add-on endpoint');
  const owned = reqs.filter(q => q.p.startsWith('/api/nav/p1/')); ok(owned.length >= 8 && owned.every(q => q.h['x-apex-owner'] === KEY || q.h['x-apex-owner'] === 'x'.repeat(43)), name + ' every owner request used the in-memory key header');
  await ctx.close(); await S.stop();
}

(async () => {
  const browser = await chromium.launch();
  try {
    await scenario(browser, 'desktop', { width: 1280, height: 900 });
    await scenario(browser, 'mobile', { width: 390, height: 844 });
  } finally { await browser.close(); }
  console.log('screenshots: ' + SHOTS);
  console.log('CHROMIUM_LIBRARY: PASS checks=' + checks + ' viewports=desktop,mobile');
})().catch(e => { console.error(e); process.exit(1); });
