#!/usr/bin/env python3
"""D-APEX-FPD-20261213-08 only. Separate binary emission, never NI or release."""
import collections, contextlib, fcntl, gzip, hashlib, json, os, pathlib, shutil, subprocess, sys, time, types, zipfile
P=pathlib.Path; HERE=P(__file__).resolve().parent
PINS=json.loads((HERE/'PINS.json').read_text()); sys.dont_write_bytecode=True
sys.path[:0]=[str(HERE/'code/generator'),str(HERE/'code/reference')]
import graph2 as G
from compile_graph2 import emit
from osm_graph2 import Compiler
CAP={'schema':'apex-map-d1-runtime-capabilities/1','graph_contracts':[G.CONTRACT],'features':{k:'SUPPORTED' for k in G.CAPS+[G.OVERLAY_CAP]}}
MARK='LAB_UNVALIDATED / NOT_FOR_NAVIGATION'
def need(x,msg):
 if not x: raise RuntimeError(msg)
def sha(p):
 h=hashlib.sha256()
 with P(p).open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''): h.update(b)
 return h.hexdigest()
def read(p):return json.loads(P(p).read_text())
def write(p,x):P(p).write_text(json.dumps(x,ensure_ascii=False,sort_keys=True,indent=2)+'\n')
def pinned(ir):
 for n,h in PINS['code'].items():need(sha(HERE/n)==h,'code identity '+n)
 gate=read(ir/'pre-generation-gate.json'); m=read(ir/'ir-manifest.json')
 need(m['schema']=='apex-sr-ir-manifest/1' and m['mode']=='LEDGER_ONLY_IR' and m['binary']=='NOT_RUN' and m['graph_emitted'] is False,'IR stage identity')
 need(m['source']['pbf_sha256']==PINS['poland']['sha256'] and m['source']['scope']=='POLAND_COUNTRY_LAB','not country source')
 need(m['condition_coverage_utc']==PINS['coverage'] and m['tzif_sha256']==PINS['tzif_sha256'],'time pin')
 names={'ir-full.json.gz','ir-graph.json.gz','source-resolution.json','source-closure.json','source-ledger.jsonl','pre-generation-gate.json'}
 need(set(m['files'])==names,'IR manifest coverage')
 for n,h in m['files'].items():need(sha(ir/n)==h,'IR identity '+n)
 need(gate['map_generated'] is False and gate['status'] in ('PASS','NO_GO_PRE_GENERATION'),'original compiler gate')
 need(gate['source_missing_members']==0,'source reference closure missing; LAB emission refused; preserve evidence')
 counts=collections.Counter();n=0
 for line in (ir/'source-ledger.jsonl').open():
  n+=1;r=json.loads(line)
  if r['status'].startswith('BLOCK'):counts[r['status']]+=1
 need(n==gate['ledger_rows'] and dict(counts)==gate['blocker_breakdown'] and sum(counts.values())==gate['compiler_blockers'],'national ledger parity')
 need(m['edges']==gate['edges'] and m['groups']==gate['groups'],'IR counts')
 return gate,m

def full(ir,m):
 with gzip.open(ir/'ir-full.json.gz','rt') as f:x=json.load(f)
 need(x['schema']=='apex-sr-ir-full/1' and x['source']==m['source'] and x['coverage']==m['condition_coverage_utc'],'full IR metadata')
 for k in ('edges','groups','access_rules','conditions'):need(len(x[k])==m[k],k+' count')
 return x

def emit_phase(ir,out):
 gate,m=pinned(ir);x=full(ir,m);nodes={n['id']:n['coord_e6'] for n in x['nodes']};byout=collections.defaultdict(list)
 for e in x['edges']:byout[e['from']].append(e)
 # Original, unchanged algorithm: IR order is preserved, no new access decisions.
 shortcuts=Compiler.shortcuts(types.SimpleNamespace(edges=x['edges'],nodes=nodes,byout=byout))
 del byout,nodes
 print('EMIT',len(x['edges']),len(x['nodes']),len(shortcuts),flush=True)
 graph=out/'offline-reference'/'graph';graph.parent.mkdir()
 normalized={k:x[k] for k in ('nodes','edges','groups','conditions','access_rules')};normalized.update(shortcuts=shortcuts,condition_coverage_utc=x['coverage'],source={'kind':'synthetic','id':'POLAND-real-national-IR-reference-adapter-NOT_FOR_NAVIGATION','time_zone':'Europe/Warsaw','tzdb_version':m['source']['tzdb_version']})
 result=emit(normalized,graph,validate=False)
 result.update(lab_status='LAB_UNVALIDATED',not_for_navigation=True,production_gate='NO_GO',unresolved_release_blockers=gate['compiler_blockers'],actual_source=m['source'],reference_adapter_only=True)
 write(graph/'manifest.json',result)
 write(out/'emission.json',{'graph_generation_id':result['graph_generation_id'],'nodes':len(x['nodes']),'edges':len(x['edges']),'groups':len(x['groups']),'conditions':len(x['conditions']),'access_rules':len(x['access_rules']),'shortcuts':len(shortcuts),'binary_files':len(result['graph_files']),'status':'EMITTED_LAB_PENDING_STRUCTURAL_VALIDATION'})

def parity_phase(ir,out):
 _,m=pinned(ir);x=full(ir,m);graph=out/'offline-reference'/'graph';mf=read(graph/'manifest.json')
 edges=sorted(x['edges'],key=lambda e:(e['way'],e['i0'],e['i1'],e['from'],e['to']));ids={e['label']:i for i,e in enumerate(edges,1)};nodes={n['id']:tuple(n['coord_e6']) for n in x['nodes']};need(len(ids)==len(edges),'duplicate edges');seen=bytearray(len(edges)+1);seen_nodes=set();n=0
 for p in sorted((graph/'core').glob('*.ntg2')):
  b=p.read_bytes();la,lo,nn,ne,np,ns,z=G.read_header(b,G.H,b'NTG2');nr,off=G.section(b,G.H.size,G.N,nn);er,off=G.section(b,off,G.E,ne);pts,off=G.section(b,off,G.P,np);names=b[off:off+ns];G.finish(b,off+ns)
  for nid,lat,lon,first,count in nr:
   need(nid not in seen_nodes and nodes[nid]==(lat,lon),'node parity');seen_nodes.add(nid)
   for row in er[first:first+count]:
    eid=row[0];need(0<eid<=len(edges) and not seen[eid],'edge identity parity');seen[eid]=1;e=edges[eid-1];cell=tuple(v//100000 for v in nodes[e['to']]);shape=[tuple(q) for q in e['shape_e6']];name=e.get('name','').encode();sp,sc,no,nl=row[16:20]
    expected=(eid,e['way'],e['i0'],e['i1'],e['to'],*cell,e['length_m'],e['speed_kmh'],e['road_class'],e.get('flags',0),e['surface'],e['priority'],e['curvature'],e['access_mask'],e['destination_mask'],sp,sc,no,nl,0)
    need(e['from']==nid and row==expected and pts[sp:sp+sc]==shape and names[no:no+nl]==name,'edge payload parity '+str(eid));n+=1
 need(n==len(edges) and len(seen_nodes)==len(nodes),'incomplete graph parity')
 b=(graph/'core/maneuvers.ntm2').read_bytes();ng,np,nr,*_=G.read_header(b,G.MH,b'NTM2');gs,off=G.section(b,G.MH.size,G.G,ng);ps,off=G.section(b,off,G.PAT,np);rs,off=G.section(b,off,G.ID,nr);G.finish(b,off)
 actual=[(rel,kind,cid,mask,tuple(tuple(r[0] for r in rs[i:i+l]) for i,l in ps[first:first+cnt])) for rel,gid,cid,mask,kind,z,first,cnt in gs]
 expected=sorted((g['relation'],g['kind'],g['condition'],g['mask'],tuple(sorted(tuple(ids[e] for e in p) for p in g['patterns']))) for g in x['groups']);need(actual==expected,'group parity')
 b=(graph/'core/conditions.ntc2').read_bytes();nc,ni,na,start,end,z=G.read_header(b,G.CH,b'NTC2');cs,off=G.section(b,G.CH.size,G.C,nc);iv,off=G.section(b,off,G.I,ni);ac,off=G.section(b,off,G.A,na);G.finish(b,off)
 need([start,end]==x['coverage'] and [(k,iv[f:f+c]) for cid,k,f,c in cs]==[(c['kind'],sorted(tuple(i) for i in c['intervals'])) for c in x['conditions']],'condition parity')
 need(ac==sorted((ids[a['edge']],a['condition'],a['mask'],a['effect'],0) for a in x['access_rules']),'access parity')
 need(read(graph/'edge-labels.json')==ids,'label mapping parity')
 write(out/'binary-ir-parity.json',{'status':'PASS_BINARY_IR_PARITY_ONLY','nodes':len(nodes),'edges':n,'groups':ng,'conditions':nc,'access_rules':na,'graph_generation_id':mf['graph_generation_id']})

def structural_phase(ir,out):
 graph=out/'offline-reference'/'graph';g=G.Graph(graph,CAP);e=read(out/'emission.json');need(len(g.nodes)==e['nodes'] and len(g.edges)==e['edges'] and len(g.groups)==e['groups'] and len(g.conditions)==e['conditions'] and sum(map(len,g.access.values()))==e['access_rules'] and sum(map(len,g.overlays.values()))==e['shortcuts'],'reference read count parity')
 write(out/'binary-reference-read.json',{'status':'PASS_BINARY_REFERENCE_STRUCTURAL_READ_ONLY','graph_generation_id':g.manifest['graph_generation_id'],'nodes':len(g.nodes),'edges':len(g.edges),'groups':len(g.groups),'conditions':len(g.conditions),'access_rules':sum(map(len,g.access.values())),'shortcuts':sum(map(len,g.overlays.values())),'native_apex_runtime':'NOT_RUN','routing_legality':'UNVALIDATED','publication_authorized':False,'integration_authorized':False})

if __name__=='__main__':
 phase,ir,out=sys.argv[1:];ir=P(ir);out=P(out)
 {'emit':emit_phase,'parity':parity_phase,'structural':structural_phase}[phase](ir,out)
