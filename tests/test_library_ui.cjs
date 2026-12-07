/* Executes the actual routesCard implementation using a minimal DOM double.
   Not a browser layout/rendering test (that is the Chromium screenshot step). R8.2: owner unlock in RAM only,
   explicit "Zachowaj w Moich trasach", effective_saved, schema:2 unified library, owner v2 actions. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { webcrypto } = require('node:crypto');
const js=fs.readFileSync(path.join(__dirname,'../nt1100_jazdy/www/nav.js'),'utf8');
const start=js.indexOf('/* ---- R8.2 helpers: odblokowanie');
assert.ok(js.indexOf('let RC=null;\nfunction routesCard(V)')>start);
const end=js.indexOf('// arkusz akcji',start);
assert.ok(start>=0&&end>start);
const code=js.slice(start,end);
// the unlock code must not touch any persistent/visible channel
for(const banned of ['localStorage','sessionStorage','location.','document.cookie','console.','history.'])assert.ok(!code.includes(banned),'banned token in routesCard code: '+banned);
class Element {
  constructor(tag,cls,text){this.tag=tag;this.cls=cls;this.text=text||'';this.children=[];this.style={};this.handlers={};this.open=false;this.value='';}
  append(...nodes){this.children.push(...nodes)}
  set textContent(text){this.text=text;this.children=[]}
  addEventListener(event,fn){this.handlers[event]=fn}
}
const el=(...args)=>new Element(...args);
const elements=(n)=>[n,...(n.children||[]).filter(x=>typeof x==='object').flatMap(elements)];
const row=(id,name,extra={})=>({id,name,km:207,min:209,created:1,version:99,...extra});
const tick=()=>new Promise(r=>setImmediate(r));
const SECRET='S'.repeat(43);

function make(dataOver={},over={}){
  const saved=row(1,'Saved by user',{zapisana:true}), current=row(2,'Current route',{referenced:true}),
        old=row(3,'Legacy unknown'),tech=row(4,'Technical'),arch=row(5,'Archived',{library_archived:true});
  const data={current:2,settings:{vehicle:'auto'},routes:[saved,current,old,tech,arch],library:{schema:1,sections:{saved:[saved],in_use:[current],review:[old],technical:[tech],archive:[arch]}},...dataOver};
  const root=el('div');const calls={fetch:[],post:[],toasts:[],shown:[],sheets:[]};
  const ctx={NV:{data},root,el,devStatus:()=>null,dur:String,when:String,VN:String,devList:()=>[],ib:()=>el('button','more'),ICO:{},
    actSheet:(name,a)=>{calls.sheets.push(name);ctx.actions=a},post:async(p,b)=>{calls.post.push({path:p,body:b});return {}},J:async()=>ctx.NV.data,toast:e=>calls.toasts.push(e),
    sheet:()=>{},showRoute:r=>calls.shown.push(r),pickDev:cb=>cb(null),simulate:()=>{},startDrive:async()=>{},shareGpx:async()=>{},
    crypto:webcrypto,fetch:async(url,o)=>{calls.fetch.push({url,o});return ctx.fetchImpl(url,o)},fetchImpl:async()=>{throw new Error('no network in this scenario')},
    TextEncoder,DataView,Uint8Array,ArrayBuffer,Promise,Array,String,Number,Math,JSON,Error,...over};
  vm.createContext(ctx);vm.runInContext(code+'\nroutesCard(root)',ctx);
  return {ctx,root,calls,names:()=>elements(root).map(n=>n.text),data};
}
const resp=(status,json,buf)=>({ok:status>=200&&status<300,status,json:async()=>json,arrayBuffer:async()=>buf});

function ntr(points,name='Syntetyczna'){            // exact NTR1 layout: 70-byte header + 14-byte points
  const b=Buffer.alloc(70+points.length*14);b.write('NTR1',0,'ascii');b.writeUInt8(1,4);b.writeUInt32LE(points.length,16);b.write(name,30,'utf8');
  points.forEach((p,i)=>{const o=70+i*14;b.writeInt32LE(Math.round(p[0]*1e6),o);b.writeInt32LE(Math.round(p[1]*1e6),o+4);b.writeUInt32LE(i*100,o+8)});
  return b;
}
const sha256=async b=>Buffer.from(await webcrypto.subtle.digest('SHA-256',b)).toString('hex');

// unified schema 2 JSON in the shape agreed in CONTRAKT-R82 section "Jedna biblioteka"
const uni=(extra={})=>({ok:true,schema:2,projection_status:'complete',devices:[{device_id:'dev-v2-1',name:'Telefon v2'}],
  sections:{saved:[
      row(1,'Saved by user',{row_kind:'legacy',key:'legacy:1',zapisana:true,effective_saved:true,library_meta_version:0}),
      {row_kind:'v2_saved',key:'v2-saved:s-1',saved_id:'s-1',route_id:'r-1',revision:2,name:'Beskidy v2',distance_m:123400,duration_s:7200,meta_version:3,blob_sha256:'0'.repeat(64),
       blob_url:'api/nav/p1/route/r-1/2/blob',can:{show:true,send:true,archive:true,restore:true},sync_state:'zsynchronizowana'}],
    in_use:[row(2,'Current route',{row_kind:'legacy',key:'legacy:2',referenced:true,in_use:true})],
    review:[row(3,'Legacy unknown',{row_kind:'legacy',key:'legacy:3',effective_saved:false,library_meta_version:4}),
            {row_kind:'v2_owner',key:'v2-owner:r-9',route_id:'r-9',revision:1,name:'Capture v2',distance_m:5000,can:{archive:true}}],
    technical:[row(4,'Technical',{row_kind:'legacy',key:'legacy:4',inventory_pending:true})],
    archive:[{row_kind:'v2_saved',key:'v2-saved:s-2',saved_id:'s-2',route_id:'r-2',revision:1,name:'Stary v2',archived:true,meta_version:7,can:{restore:true,archive:true}}],
    ride_history:[{row_kind:'legacy_session',key:'legacy-session:aaaa',session_id:'aaaa',device:'tablet',status:'closed',started:5,lines:3}]},...extra});

(async()=>{
  /* ---- baseline R8.1 behaviour (schema 1, locked) ---- */
  {const t=make();const {root,names,ctx}=t;
    assert.ok(names().includes('Saved by user'));assert.ok(names().includes('Current route'));
    for(const hidden of ['Legacy unknown','Technical','Archived'])assert.ok(!names().includes(hidden));
    assert.ok(names().some(n=>n.includes('Zapisy v2 wymagają autoryzacji')));
    assert.equal(t.calls.fetch.length,0,'no owner request before unlock');
    const review=elements(root).find(n=>n.tag==='details'&&n.children[0].text.startsWith('Starsze'));
    review.open=true;review.handlers.toggle();assert.ok(names().includes('Legacy unknown'));review.handlers.toggle();assert.equal(names().filter(n=>n==='Legacy unknown').length,1);
    const more=elements(root).filter(n=>n.cls==='more');more[0].onclick();assert.ok(ctx.actions.some(a=>a[0]==='Archiwizuj (bez kasowania)'));assert.ok(!ctx.actions.some(a=>a[0]==='Usuń trasę'));
    assert.ok(!ctx.actions.some(a=>a[0]==='Zachowaj w Moich trasach'),'a saved route has nothing to keep');
    const fn=ctx.actions.find(a=>a[0]==='Archiwizuj (bez kasowania)')[1];
    await fn();const p=t.calls.post[0];
    assert.equal(p.path,'api/nav/library/archive');assert.equal(p.body.id,1);assert.equal(p.body.version,99);assert.equal(p.body.archived,true);assert.equal(p.body.library_meta_version,0);
    const all=elements(root).filter(n=>n.cls==='more');all[1].onclick();assert.ok(!ctx.actions.some(a=>a[0].startsWith('Archiwizuj')));
    ctx.NV.data={...ctx.NV.data,library:undefined};vm.runInContext('routesCard(null)',ctx);assert.ok(!names().includes('Legacy unknown'));assert.ok(names().some(n=>n.includes('zgodnego backendu')));}

  /* ---- explicit "Zachowaj w Moich trasach" for an ambiguous legacy row ---- */
  {const t=make();const {root,ctx}=t;
    const review=elements(root).find(n=>n.tag==='details'&&n.children[0].text.startsWith('Starsze'));review.open=true;review.handlers.toggle();
    const more=elements(root).filter(n=>n.cls==='more');
    const idx=elements(root).filter(n=>n.cls==='more').length-3;     // review row is the 3rd "more" after saved/in_use
    more[2].onclick();const keep=ctx.actions.find(a=>a[0]==='Zachowaj w Moich trasach');assert.ok(keep,'review row offers an explicit keep');
    ctx.NV.data.library.sections.review=[];await keep[1]();
    const p=t.calls.post.at(-1);assert.equal(p.path,'api/nav/library/promote');assert.equal(JSON.stringify(p.body),JSON.stringify({id:3,version:99,library_meta_version:0}));}
  /* an explicitly kept row (library_user_saved) is treated like saved: no second keep, and old-UI rows with effective_saved too */
  {const kept=row(7,'Kept',{library_user_saved:true,effective_saved:true,library_meta_version:2});
   const t=make({routes:[kept],library:{schema:1,sections:{saved:[kept],in_use:[],review:[],technical:[],archive:[]}}});
   elements(t.root).filter(n=>n.cls==='more')[0].onclick();assert.ok(!t.ctx.actions.some(a=>a[0]==='Zachowaj w Moich trasach'));
   await t.ctx.actions.find(a=>a[0]==='Archiwizuj (bez kasowania)')[1]();assert.equal(t.calls.post.at(-1).body.library_meta_version,2);}

  /* ---- owner unlock: RAM only, schema 2, no stale cache, errors do not leak ---- */
  {const t=make();const {ctx,root,names}=t;
    const input=elements(root).find(n=>n.tag==='input');assert.equal(input.type,'password');assert.equal(input.autocomplete,'off');
    const go=elements(root).find(n=>n.tag==='button'&&n.text==='Odblokuj zapisy v2');
    ctx.fetchImpl=async(url,o)=>resp(200,uni());
    input.value=SECRET;go.onclick();await tick();await tick();
    assert.equal(input.value,'','input is cleared immediately');
    const f=t.calls.fetch[0];assert.equal(f.url,'api/nav/p1/library');assert.equal(f.o.headers['X-Apex-Owner'],SECRET);assert.equal(f.o.method,'GET');assert.equal(f.o.redirect,'error');assert.equal(f.o.cache,'no-store');
    assert.ok(!f.url.includes(SECRET),'secret never in the URL');
    assert.ok(names().includes('Beskidy v2'));assert.ok(names().some(n=>n.includes('Zapisy v2 odblokowane')));
    assert.equal(names().filter(n=>n==='Saved by user').length,1,'a legacy row appears exactly once');
    assert.equal(names().filter(n=>n==='Current route').length,1);
    assert.ok(!names().some(n=>n.includes(SECRET)),'secret is not rendered');
    assert.ok(elements(root).filter(n=>n.cls==='nrt').map(n=>n.key).includes('v2-saved:s-1'));
    assert.ok(!elements(root).some(n=>n.tag==='input'),'no key field while unlocked');
    // grouped, collapsed groups with counters and the session history shown once
    const labels=elements(root).filter(n=>n.tag==='summary').map(n=>n.text);
    assert.ok(labels.includes('Starsze – do przejrzenia (2)'));assert.ok(labels.includes('Archiwum (1)'));assert.ok(labels.includes('Historia jazd (1)'));
    // v2 saved: archive through the owner endpoint with CAS + request id, no legacy endpoint
    const rowEls=elements(root).filter(n=>n.cls==='nrt'&&n.key==='v2-saved:s-1');const mo=elements(rowEls[0]).find(n=>n.cls==='more');
    ctx.fetchImpl=async(url,o)=>url==='api/nav/p1/library'?resp(200,uni()):resp(200,{ok:true});
    mo.onclick();const arch=ctx.actions.find(a=>a[0]==='Archiwizuj (bez kasowania)');assert.ok(arch);await arch[1]();await tick();
    const call=t.calls.fetch.find(c=>c.url==='api/nav/p1/saved-route/s-1/archive');assert.ok(call,'owner saved-route archive endpoint');
    const body=JSON.parse(call.o.body);assert.equal(body.expected_meta_version,3);assert.equal(body.archived,true);assert.match(body.request_id,/^[0-9a-f-]{36}$/);assert.equal(call.o.headers['X-Apex-Owner'],SECRET);
    assert.ok(!t.calls.post.some(p=>p.path.includes('saved-route')),'no second mutation through the legacy API');
    // v2_owner row archives through the owner artifact endpoint
    const oo=elements(root).filter(n=>n.cls==='nrt'&&n.key==='v2-owner:r-9');
    const review=elements(root).find(n=>n.tag==='details'&&n.children[0].text.startsWith('Starsze'));review.open=true;review.handlers.toggle();
    const oel=elements(root).find(n=>n.cls==='nrt'&&n.key==='v2-owner:r-9');elements(oel).find(n=>n.cls==='more').onclick();
    await ctx.actions.find(a=>a[0]==='Archiwizuj (bez kasowania)')[1]();await tick();
    const c2=t.calls.fetch.find(c=>c.url==='api/nav/p1/archive');assert.deepEqual(Object.keys(JSON.parse(c2.o.body)).sort(),['archived','expected_head','request_id','route_id']);
    // restore of an archived saved alias
    const archGroup=elements(root).find(n=>n.tag==='details'&&n.children[0].text.startsWith('Archiwum'));archGroup.open=true;archGroup.handlers.toggle();
    const ael=elements(root).find(n=>n.cls==='nrt'&&n.key==='v2-saved:s-2');elements(ael).find(n=>n.cls==='more').onclick();
    await ctx.actions.find(a=>a[0]==='Przywróć z archiwum')[1]();await tick();
    const c3=t.calls.fetch.find(c=>c.url==='api/nav/p1/saved-route/s-2/archive');assert.equal(JSON.parse(c3.o.body).archived,false);assert.equal(JSON.parse(c3.o.body).expected_meta_version,7);
    // expiry: a 403 on refresh clears the key AND the cached v2 view
    ctx.fetchImpl=async()=>resp(403,{ok:false,code:'owner_required'});
    await vm.runInContext('ownerLoad().then(()=>routesCard(null))',ctx);
    assert.ok(!names().includes('Beskidy v2'),'no stale v2 cache after an authorisation error');assert.ok(names().some(n=>n.includes('Klucz nieprawidłowy')));
    assert.ok(names().includes('Saved by user'),'legacy view keeps working');assert.ok(elements(root).some(n=>n.tag==='input'),'asks for the key again');
    assert.equal(vm.runInContext('OWN.key',ctx),'');}
  /* disabled / old backend / failure never show v2 rows */
  for(const [fx,expect] of [[()=>resp(503,{ok:false,code:'v2_unavailable'}),'wyłączone'],[()=>resp(200,{ok:true,schema:1,sections:{}}),'schema 2'],[()=>{throw new Error('boom')},'Nie udało się']]){
    const t=make();const input=elements(t.root).find(n=>n.tag==='input');t.ctx.fetchImpl=async()=>fx();input.value=SECRET;elements(t.root).find(n=>n.text==='Odblokuj zapisy v2').onclick();await tick();await tick();
    assert.ok(t.names().some(n=>n.includes(expect)),expect);assert.ok(!t.names().includes('Beskidy v2'));assert.ok(!t.names().some(n=>String(n).includes(SECRET)));}
  /* partial projection is flagged, entries are not hidden */
  {const t=make();t.ctx.fetchImpl=async()=>resp(200,uni({projection_status:'partial'}));const input=elements(t.root).find(n=>n.tag==='input');input.value=SECRET;
   elements(t.root).find(n=>n.text==='Odblokuj zapisy v2').onclick();await tick();await tick();assert.ok(t.names().some(n=>n.includes('Widok częściowy')));assert.ok(t.names().includes('Beskidy v2'));
   // lock button wipes the key and the cache
   elements(t.root).find(n=>n.text==='Zablokuj zapisy v2').onclick();assert.ok(!t.names().includes('Beskidy v2'));assert.equal(vm.runInContext('OWN.key',t.ctx),'');}

  /* ---- v2 geometry: exact blob, hash and layout validated before it is drawn ---- */
  {const pts=[[50.0,19.0],[50.01,19.02],[50.02,19.03]];const good=ntr(pts);const goodHash=await sha256(good);
   const t=make();const u=uni();u.sections.saved[1].blob_sha256=goodHash;
   t.ctx.fetchImpl=async(url)=>url==='api/nav/p1/library'?resp(200,u):resp(200,null,good.buffer.slice(good.byteOffset,good.byteOffset+good.length));
   elements(t.root).find(n=>n.tag==='input').value=SECRET;elements(t.root).find(n=>n.text==='Odblokuj zapisy v2').onclick();await tick();await tick();
   const open=()=>{const r=elements(t.root).find(n=>n.cls==='nrt'&&n.key==='v2-saved:s-1');elements(r).find(n=>n.cls==='more').onclick();return t.ctx.actions.find(a=>a[0]==='Pokaż na mapie')[1]()};
   await open();await tick();assert.equal(t.calls.shown.length,1);assert.equal(JSON.stringify(t.calls.shown[0].pts),JSON.stringify(pts));
   const f=t.calls.fetch.at(-1);assert.equal(f.url,'api/nav/p1/route/r-1/2/blob');assert.equal(f.o.headers['X-Apex-Owner'],SECRET);
   // wrong hash -> nothing is drawn
   u.sections.saved[1].blob_sha256='f'.repeat(64);t.ctx.fetchImpl=async(url)=>url==='api/nav/p1/library'?resp(200,u):resp(200,null,good.buffer.slice(good.byteOffset,good.byteOffset+good.length));
   vm.runInContext('ownerLoad().then(()=>routesCard(null))',t.ctx);await tick();await tick();await open();await tick();assert.equal(t.calls.shown.length,1);assert.ok(t.calls.toasts.some(m=>m.includes('skrót')));
   // truncated NTR with a matching hash is still refused (layout check)
   const bad=good.subarray(0,good.length-3);u.sections.saved[1].blob_sha256=await sha256(bad);
   t.ctx.fetchImpl=async(url)=>url==='api/nav/p1/library'?resp(200,u):resp(200,null,bad.buffer.slice(bad.byteOffset,bad.byteOffset+bad.length));
   vm.runInContext('ownerLoad().then(()=>routesCard(null))',t.ctx);await tick();await tick();await open();await tick();assert.equal(t.calls.shown.length,1);assert.ok(t.calls.toasts.some(m=>m.includes('uszkodzona')));}
  /* no capability flag => no promise: a v2 row without actions is read-only */
  {const t=make();const u=uni();u.sections.saved[1].can={};u.sections.saved[1].blob_url=undefined;t.ctx.fetchImpl=async()=>resp(200,u);
   elements(t.root).find(n=>n.tag==='input').value=SECRET;elements(t.root).find(n=>n.text==='Odblokuj zapisy v2').onclick();await tick();await tick();
   const r=elements(t.root).find(n=>n.cls==='nrt'&&n.key==='v2-saved:s-1');assert.ok(elements(r).some(n=>n.text==='Tylko odczyt'));assert.ok(!elements(r).some(n=>n.cls==='more'));}
  console.log('LIBRARY_UI: PASS');
})().catch(e=>{console.error(e);process.exitCode=1});
