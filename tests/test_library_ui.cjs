/* Executes the actual routesCard implementation using a minimal DOM double.
   Not a browser layout/rendering test. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const js=fs.readFileSync(path.join(__dirname,'../nt1100_jazdy/www/nav.js'),'utf8');
const start=js.indexOf('let RC=null;\nfunction routesCard(V)');
const end=js.indexOf('// arkusz akcji',start);
assert.ok(start>=0&&end>start);
class Element {
  constructor(tag,cls,text){this.tag=tag;this.cls=cls;this.text=text||'';this.children=[];this.style={};this.handlers={};this.open=false;}
  append(...nodes){this.children.push(...nodes)}
  set textContent(text){this.text=text;this.children=[]}
  addEventListener(event,fn){this.handlers[event]=fn}
}
const el=(...args)=>new Element(...args);
const elements=(n)=>[n,...(n.children||[]).filter(x=>typeof x==='object').flatMap(elements)];
const row=(id,name,extra={})=>({id,name,km:207,min:209,created:1,version:99,...extra});
const saved=row(1,'Saved by user',{zapisana:true}), current=row(2,'Current route',{referenced:true}),
      old=row(3,'Legacy unknown'),tech=row(4,'Technical'),arch=row(5,'Archived',{library_archived:true});
const data={current:2,settings:{vehicle:'auto'},routes:[saved,current,old,tech,arch],library:{schema:1,sections:{saved:[saved],in_use:[current],review:[old],technical:[tech],archive:[arch]}}};
let actions,posted;
const root=el('div');const ctx={NV:{data},root,el,devStatus:()=>null,dur:String,when:String,VN:String,devList:()=>[],ib:()=>el('button','more'),ICO:{},actSheet:(name,a)=>actions=a,post:async(path,body)=>{posted={path,body}},J:async()=>data,toast:e=>{throw Error(e)}};
vm.createContext(ctx);
vm.runInContext(js.slice(start,end)+'\nroutesCard(root)',ctx);
const names=()=>elements(root).map(n=>n.text);
assert.ok(names().includes('Saved by user'));assert.ok(names().includes('Current route'));
for(const hidden of ['Legacy unknown','Technical','Archived'])assert.ok(!names().includes(hidden));
const review=elements(root).find(n=>n.tag==='details'&&n.children[0].text.startsWith('Starsze'));
review.open=true;review.handlers.toggle();assert.ok(names().includes('Legacy unknown'));review.handlers.toggle();assert.equal(names().filter(n=>n==='Legacy unknown').length,1);
const more=elements(root).filter(n=>n.cls==='more');more[0].onclick();assert.ok(actions.some(a=>a[0]==='Archiwizuj (bez kasowania)'));assert.ok(!actions.some(a=>a[0]==='Usuń trasę'));
const fn=actions.find(a=>a[0]==='Archiwizuj (bez kasowania)')[1];
(async()=>{await fn();assert.equal(posted.path,'api/nav/library/archive');assert.equal(posted.body.id,1);assert.equal(posted.body.version,99);assert.equal(posted.body.archived,true);const all=elements(root).filter(n=>n.cls==='more');all[1].onclick();assert.ok(!actions.some(a=>a[0].startsWith('Archiwizuj')));ctx.NV.data={...data,library:undefined};vm.runInContext('routesCard(null)',ctx);assert.ok(!names().includes('Legacy unknown'));assert.ok(names().some(n=>n.includes('zgodnego backendu')));console.log('LIBRARY_UI: PASS');})().catch(e=>{console.error(e);process.exitCode=1});
