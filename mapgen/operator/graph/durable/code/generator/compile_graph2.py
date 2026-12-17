"""Deterministic MAP graph2 binary emitter from a normalized graph IR.
IR must be supplied by the OSM compiler; this module does not claim OSM legality.
Writes only a new directory. No production installation or publication.
"""
import argparse,json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'reference'))
from graph2 import *

def emit(ir,out,validate=True):
    out=Path(out); require(not out.exists(),'output exists'); out.mkdir(parents=True); core=out/'core';core.mkdir()
    nodes={int(x['id']):tuple(x['coord_e6']) for x in ir['nodes']};require(len(nodes)==len(ir['nodes']),'duplicate node')
    cell=lambda n:tuple(x//100000 for x in nodes[n]); edges=sorted(ir['edges'],key=lambda x:(x['way'],x['i0'],x['i1'],x['from'],x['to']))
    ids={e['label']:i for i,e in enumerate(edges,1)};require(len(ids)==len(edges),'duplicate label'); by_node={n:[] for n in nodes};by_cell={}
    for e in edges:by_node[e['from']].append(e)
    for n in sorted(nodes):by_cell.setdefault(cell(n),[]).append(n)
    for (lat,lon),ns in sorted(by_cell.items()):
        nr=[];er=[];pts=[];names=b''
        for n in ns:
            nr.append((n,*nodes[n],len(er),len(by_node[n])))
            for e in by_node[n]:
                shape=[tuple(p) for p in e['shape_e6']]; name=e.get('name','').encode('utf-8'); flags=e.get('flags',0); require(bool(flags&8)==(e['i1']<e['i0']),'reverse flag')
                er.append((ids[e['label']],e['way'],e['i0'],e['i1'],e['to'],*cell(e['to']),e['length_m'],e['speed_kmh'],e['road_class'],flags,e['surface'],e['priority'],e['curvature'],e['access_mask'],e['destination_mask'],len(pts),len(shape),len(names),len(name),0));pts+=shape;names+=name
        (core/f'g_{lat}_{lon}.ntg2').write_bytes(cell_bytes(lat,lon,nr,er,pts,names))
    gs=[];ps=[];refs=[]
    groups=[(g['relation'],g['kind'],g['condition'],g['mask'],tuple(sorted(tuple(ids[e] for e in p) for p in g['patterns']))) for g in ir.get('groups',[])]
    for i,(relation,kind,cond,m,patterns) in enumerate(sorted(groups),1):
        gs.append((relation,i,cond,m,kind,0,len(ps),len(patterns)))
        for p in patterns:ps.append((len(refs),len(p)));refs+=p
    (core/'maneuvers.ntm2').write_bytes(man_bytes(gs,ps,refs))
    cs=[];iv=[]
    for i,c in enumerate(ir.get('conditions',[]),1):
        intervals=sorted(tuple(x) for x in c['intervals']);cs.append((i,c['kind'],len(iv),len(intervals)));iv+=intervals
    ac=sorted((ids[x['edge']],x['condition'],x['mask'],x['effect'],0) for x in ir.get('access_rules',[]));start,end=ir['condition_coverage_utc']
    (core/'conditions.ntc2').write_bytes(cond_bytes(cs,iv,ac,start,end))
    overlays={};by_label={e['label']:e for e in edges}
    for p in ir.get('shortcuts',[]):
        a=by_label[p[0]]['from'];b=by_label[p[-1]]['to'];overlays.setdefault(cell(a),[]).append((a,b,tuple(ids[e] for e in p)))
    for (lat,lon),rs in sorted(overlays.items()):
        os=[];refs=[]
        for a,b,p in sorted(rs):os.append((a,b,len(refs),len(p)));refs+=p
        (core/f'o_{lat}_{lon}.nto2').write_bytes(ov_bytes(lat,lon,os,refs))
    inventory=[{'path':p.relative_to(out).as_posix(),'bytes':p.stat().st_size,'sha256':sha(p.read_bytes())} for p in sorted(core.iterdir())]
    m={'schema':'apex-map-graph-manifest/2','version':2,'graph_contract':CONTRACT,'role':'SYNTHETIC_FIXTURE','required_capabilities':CAPS+([OVERLAY_CAP] if overlays else []),'graph_generation_id':digest_inventory(inventory),'graph_files':inventory,'source':ir['source'],'condition_coverage_utc':[start,end],'publication_authorized':False,'integration_authorized':False}
    # current emitter stages graph-only output. Production MAP package assembly is explicitly not performed.
    (out/'manifest.json').write_text(json.dumps(m,indent=2,ensure_ascii=False)+'\n'); (out/'edge-labels.json').write_text(json.dumps(ids,indent=2)+'\n')
    caps={'schema':'apex-map-d1-runtime-capabilities/1','graph_contracts':[CONTRACT],'features':{k:'SUPPORTED' for k in CAPS+[OVERLAY_CAP]}}
    if validate:Graph(out,caps) # structural proof only
    return m
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('normalized_ir');p.add_argument('output');a=p.parse_args();print(json.dumps(emit(json.loads(Path(a.normalized_ir).read_text()),a.output),indent=2))
