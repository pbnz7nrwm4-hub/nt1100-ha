"""Deterministic binary fixture producer. Run from any directory."""
from graph2 import *
import shutil
ROOT=Path(__file__).resolve().parents[1]/'fixtures'; T=1796601600; END=T+86400*7
CAP={'schema':'apex-map-d1-runtime-capabilities/1','graph_contracts':[CONTRACT],'features':{k:'SUPPORTED' for k in CAPS+[OVERLAY_CAP]},'evidence_scope':'SYNTHETIC_REFERENCE_ONLY'}
LEGACY={'schema':'apex-map-d1-runtime-capabilities/1','graph_contracts':['apex-map-d1-graph/1'],'features':{},'evidence_scope':'SYNTHETIC_REFERENCE_ONLY'}
CASES=[]
def dump(p,x):p.write_text(json.dumps(x,indent=2,ensure_ascii=False)+'\n')
def make(name,edges,groups=(),conditions=(),access=(),overlays=(),cross=False):
    # edge tuple label, from, to, way, source index from/to, base mask, destination mask, length.
    root=ROOT/name; root.mkdir(parents=True,exist_ok=True); core=root/'core'; core.mkdir(exist_ok=True)
    nodes=sorted({n for e in edges for n in e[1:3]}); coords={n:(50000000+(100000 if cross and n>=3 else 0)+n*100,19000000+n*100) for n in nodes}
    edges=sorted(edges,key=lambda x:(x[3],x[4],x[5],x[1],x[2])); ids={e[0]:i for i,e in enumerate(edges,1)}
    by_node={n:[] for n in nodes}; cell=lambda n:tuple(x//100000 for x in coords[n]); by_cell={}
    for e in edges:by_node[e[1]].append(e)
    for n in nodes:by_cell.setdefault(cell(n),[]).append(n)
    for (lat,lon),ns in sorted(by_cell.items()):
        nr=[]; er=[]; pr=[]; names=b''
        for n in ns:
            nr.append((n,*coords[n],len(er),len(by_node[n])))
            for label,a,b,way,i0,i1,m,d,l in by_node[n]:
                raw=label.encode(); er.append((ids[label],way,i0,i1,b,*cell(b),l,40,6,8 if i1<i0 else 0,0,100,250,m,d,len(pr),2,len(names),len(raw),0)); pr.extend((coords[a],coords[b])); names+=raw
        (core/f'g_{lat}_{lon}.ntg2').write_bytes(cell_bytes(lat,lon,nr,er,pr,names))
    gs=[]; ps=[]; rs=[]
    for j,(rel,cid,m,kind,seqs) in enumerate(groups,1):
        seqs=sorted(tuple(ids[x] for x in s) for s in seqs); gs.append((rel,j,cid,m,kind,0,len(ps),len(seqs)))
        for s in seqs:ps.append((len(rs),len(s))); rs.extend(s)
    (core/'maneuvers.ntm2').write_bytes(man_bytes(gs,ps,rs))
    cs=[]; iv=[]
    for cid,(kind,intervals) in enumerate(conditions,1):cs.append((cid,kind,len(iv),len(intervals))); iv.extend(intervals)
    (core/'conditions.ntc2').write_bytes(cond_bytes(cs,iv,sorted((ids[e],c,m,eff,0) for e,c,m,eff in access),T,END))
    ov={}
    for seq in overlays:
        a=next(e[1] for e in edges if e[0]==seq[0]); b=next(e[2] for e in edges if e[0]==seq[-1]); ov.setdefault(cell(a),[]).append((a,b,tuple(ids[x] for x in seq)))
    for (lat,lon),rows in sorted(ov.items()):
        rr=[]; refs=[]
        for a,b,s in sorted(rows):rr.append((a,b,len(refs),len(s))); refs.extend(s)
        (core/f'o_{lat}_{lon}.nto2').write_bytes(ov_bytes(lat,lon,rr,refs))
    manifest(root)
    dump(root/'edge-labels.json',ids);return ids

def manifest(root):
    inv=[{'path':p.relative_to(root).as_posix(),'bytes':p.stat().st_size,'sha256':sha(p.read_bytes())} for p in sorted((root/'core').iterdir()) if p.is_file()]
    m={'schema':'apex-map-graph-manifest/2','version':2,'graph_contract':CONTRACT,'role':'SYNTHETIC_FIXTURE','required_capabilities':CAPS+([OVERLAY_CAP] if any(p['path'].endswith('.nto2') for p in inv) else []),'graph_generation_id':digest_inventory(inv),'graph_files':inv,'publication_authorized':False,'integration_authorized':False,'source':{'kind':'synthetic','id':root.name,'time_zone':'UTC','tzdb_version':'not_applicable'},'condition_coverage_utc':[T,END]}
    dump(root/'manifest.json',m)

def edge(s,a,b,w=None,i0=0,i1=1,m=3,d=0,l=10):return (s,a,b,w if w is not None else 100+a*10+b,i0,i1,m,d,l)
def case(f,name,labels,expect,p=1,start=1,end=None,window=(T,T+3600),sd=False,gd=False,op='replay',expected_length=None):
    ids=json.loads((ROOT/f/'edge-labels.json').read_text()); seq=[ids[x] for x in labels]
    c={'fixture':f,'id':name,'profile':p,'start_node':start,'goal_node':end,'time_window_utc':list(window),'start_destination_authorized':sd,'goal_destination_authorized':gd,'operation':op,'edges':seq,'expected':expect}
    if expected_length is not None:c['expected_length_m']=expected_length
    CASES.append(c)
def build():
    dump(ROOT/'capabilities-reference.json',CAP);dump(ROOT/'capabilities-legacy.json',LEGACY)
    # one fixture contains a multi-cell via-way, overlapping NO, shortcut witnesses that violate ONLY or NO.
    es=[edge('a',1,2),edge('v1',2,3),edge('v2',3,4),edge('t',4,5),edge('x',2,6),edge('y',3,7),edge('z',4,8),edge('join',6,3),edge('out',5,9)]
    make('via-only',es,[(501,0,3,2,[['a','v1','v2','t']])],overlays=[['v1','v2'],['a','x'],['v2','t'],['a','v1','v2','t']],cross=True)
    for id,s,ok in [('valid',['a','v1','v2','t'],'PASS'),('early-deviation',['a','x'],'ILLEGAL'),('middle-deviation',['a','v1','y'],'ILLEGAL'),('wrong-exit',['a','v1','v2','z'],'ILLEGAL'),('stopping-mid-prefix',['a','v1'],'PASS')]:case('via-only',id,s,ok)
    case('via-only','no-approach-no-rule',['v1','y'],'PASS',start=2);case('via-only','exact-route',['a','v1','v2','t'],'PASS',end=5,op='route',expected_length=40);case('via-only','macro-cannot-bypass',[],'NO_PATH',end=8,op='route') # alternate join? only a triggers, no exit 8
    make('via-no',es,[(502,0,3,1,[['a','v1','v2','t']])],overlays=[['a','v1','v2','t'],['v1','v2'],['v2','t']],cross=True)
    case('via-no','complete-no',['a','v1','v2','t'],'ILLEGAL');case('via-no','prefix-ok',['a','v1','v2'],'PASS');case('via-no','deviation-ok',['a','x','join','v2','t'],'PASS');case('via-no','route-finds-alternate',['a','x','join','v2','t'],'PASS',end=5,op='route',expected_length=50)
    make('uturn',[edge('in',1,2,2**40+7,0,1),edge('reverse',2,1,2**40+7,1,0),edge('straight',2,3,2**40+7,1,2),edge('other',2,4,7)],[(503,0,3,1,[['in','reverse']])])
    case('uturn','forbidden-reverse',['in','reverse'],'ILLEGAL');case('uturn','same-way-straight',['in','straight'],'PASS');case('uturn','low32-collision-distinct',['in','other'],'PASS')
    make('vehicle',[edge('a',1,2,m=3),edge('car',2,3,m=1),edge('moto',2,4,m=2),edge('back',2,1,m=2),edge('both',2,5,m=3)],[(504,0,1,1,[['a','both']])])
    for p,label,expected in [(1,'car','PASS'),(2,'car','ILLEGAL'),(1,'moto','ILLEGAL'),(2,'moto','PASS'),(1,'back','ILLEGAL'),(2,'back','PASS'),(1,'both','ILLEGAL'),(2,'both','PASS')]:case('vehicle',f'{p}-{label}',['a',label],expected,p=p)
    make('conditional',[edge('a',1,2),edge('b',2,3),edge('grant',2,4,m=0),edge('unknown-deny',2,5),edge('unknown-grant',2,6,m=0),edge('deny',2,7),edge('dest',2,8)],[(505,1,3,1,[['a','b']])],[(1,[(T+1800,T+7200)]),(2,[])],[('grant',1,3,1),('unknown-deny',2,3,0),('unknown-grant',2,3,1),('deny',1,3,0),('dest',1,3,2)])
    for id,label,window,ok in [('before','b',(T,T+1800),'PASS'),('overlap','b',(T,T+3600),'ILLEGAL'),('after','b',(T+7200,T+8000),'PASS'),('grant-all','grant',(T+1800,T+3600),'PASS'),('grant-part','grant',(T,T+3600),'ILLEGAL'),('unknown-deny','unknown-deny',(T,T+100),'ILLEGAL'),('unknown-grant','unknown-grant',(T,T+100),'ILLEGAL'),('deny-overlap','deny',(T,T+3600),'ILLEGAL'),('deny-before','deny',(T,T+1800),'PASS'),('dest-no-proof','dest',(T,T+3600),'ILLEGAL')]:case('conditional',id,['a',label],ok,window=window)
    case('conditional','coverage-outside',[],'UNSUPPORTED',window=(T-1,T+1));case('conditional','profile-unknown',[],'UNSUPPORTED',p=3)
    make('only-dead',[edge('a',1,2),edge('b',2,3),edge('exit',3,4),edge('other',2,5)],[(506,0,3,3,[['a','b']])]);case('only-dead','dead-prefix',['a','b'],'PASS');case('only-dead','dead-exit',['a','b','exit'],'ILLEGAL');case('only-dead','deviation',['a','other'],'ILLEGAL')
    make('overlap',[edge('a',1,2),edge('b',2,3),edge('c',3,4),edge('d',3,5),edge('e',4,6)],[(507,0,3,2,[['a','b','c'],['a','b','d']]),(508,0,3,1,[['b','c']])]);case('overlap','and-across-rules',['a','b','c'],'ILLEGAL');case('overlap','or-within-rule',['a','b','d'],'PASS')
    make('destination',[edge('a',1,2),edge('d',2,3,d=3),edge('b',3,4),edge('e',3,5,d=3)]);case('destination','no-through',['a','d','b'],'ILLEGAL',gd=True);case('destination','terminal-suffix',['a','d','e'],'PASS',gd=True);case('destination','initial-prefix',['d','b'],'PASS',start=2,sd=True);case('destination','no-authority',['a','d'],'ILLEGAL')
    # Negative binary data fixtures with freshly computed inventory so parser (not just SHA) is exercised.
    base=ROOT/'uturn'
    for name,which,transform in [('bad-magic','ntg2',lambda b:b'NTG1'+b[4:]),('bad-version','ntg2',lambda b:b[:4]+b'\x03'+b[5:]),('truncated','ntg2',lambda b:b[:-1]),('trailing','ntg2',lambda b:b+b'\0'),('bad-rule-kind','ntm2',lambda b:b[:MH.size+17]+b'\x63'+b[MH.size+18:]),('missing-edge','ntm2',lambda b:b[:-8]+ID.pack(999999))]:
        dst=ROOT/name; shutil.copytree(base,dst,dirs_exist_ok=True); f=next((dst/'core').glob('*.'+which));f.write_bytes(transform(f.read_bytes()));manifest(dst);CASES.append({'fixture':name,'id':name,'operation':'load','expected':'REJECT'})
    dst=ROOT/'bad-hash';shutil.copytree(base,dst,dirs_exist_ok=True);f=next((dst/'core').glob('*.ntg2'));f.write_bytes(f.read_bytes()+b'\0');CASES.append({'fixture':'bad-hash','id':'hash-mismatch','operation':'load','expected':'REJECT'})
    CASES.append({'fixture':'uturn','id':'legacy-capability-reject','operation':'load','capabilities':'legacy','expected':'REJECT'})
    # Explicit fragment boundary state test, and negative capability/inventory cases.
    case('via-only','two-fragments-valid',['a','v1','v2','t'],'PASS',op='chunks');CASES[-1]['chunks']=[1,2,1]
    case('via-only','two-fragments-illegal',['a','v1','v2','z'],'ILLEGAL',op='chunks');CASES[-1]['chunks']=[1,2,1]
    case('via-no','no-across-fragments',['a','v1','v2','t'],'ILLEGAL',op='chunks');CASES[-1]['chunks']=[2,2]
    make('unknown-restriction',[edge('a',1,2),edge('b',2,3)],[(509,1,3,1,[['a','b']])],[(2,[])])
    case('unknown-restriction','unknown-is-active',['a','b'],'ILLEGAL')
    make('overlapping-prefixes',[edge('a',1,2),edge('b',2,1),edge('c',1,3)],[(510,0,3,1,[['a','b','a','b','c']])]);case('overlapping-prefixes','long-no',['a','b','a','b','c'],'ILLEGAL');case('overlapping-prefixes','second-occurrence',['a','b','a','b','a','b','c'],'ILLEGAL');case('overlapping-prefixes','short-prefix',['a','b','c'],'PASS')
    make('only-single',[edge('a',1,2),edge('b',2,3),edge('c',2,4)],[(511,0,3,2,[['a','b']])]);case('only-single','legal',['a','b'],'PASS');case('only-single','illegal',['a','c'],'ILLEGAL')
    # Full-u64 node and way IDs are exercised by writer roundtrip; malformed edge mask/reserved exercise parser.
    for name,transform in [('bad-reserved',lambda b:b[:28]+b'\x01'+b[29:]),('bad-mask',lambda b:b[:H.size+H.unpack_from(b)[6]*N.size+46]+b'\x04'+b[H.size+H.unpack_from(b)[6]*N.size+47:])]:
        dst=ROOT/name; shutil.copytree(base,dst,dirs_exist_ok=True);f=next((dst/'core').glob('*.ntg2'));f.write_bytes(transform(f.read_bytes()));manifest(dst);CASES.append({'fixture':name,'id':name,'operation':'load','expected':'REJECT'})
    for name,change in [('bad-generation',lambda m:m.update(graph_generation_id='0'*64)),('bad-coverage',lambda m:m.update(condition_coverage_utc=[T,END+1])),('missing-capability-declaration',lambda m:m['required_capabilities'].remove(CAPS[0]))]:
        dst=ROOT/name;shutil.copytree(base,dst,dirs_exist_ok=True);p=dst/'manifest.json';m=json.loads(p.read_text());change(m);dump(p,m);CASES.append({'fixture':name,'id':name,'operation':'load','expected':'REJECT'})
    dst=ROOT/'mixed-legacy';shutil.copytree(base,dst,dirs_exist_ok=True);(dst/'core/g_500_190.ntg').write_bytes(b'NTG1');CASES.append({'fixture':'mixed-legacy','id':'mixed-legacy','operation':'load','expected':'REJECT'})
    CASES.append({'fixture':'uturn','id':'capability-not-verified','operation':'load','capabilities':'not-verified','expected':'REJECT'})
    CASES.append({'fixture':'via-only','id':'missing-overlay-capability','operation':'load','capabilities':'no-overlay','expected':'REJECT'})
    dump(ROOT/'cases.json',CASES)
if __name__=='__main__':build()
