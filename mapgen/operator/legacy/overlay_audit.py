"""Structural NTO1 verification and contextual shortcut regression on NTG cells.
No runtime proof: the stored shortcut has no incoming-way state at its boundary.
"""
import argparse,collections,heapq,json,math,struct,zipfile
from pathlib import Path
from beta_acceptance import GRAPH_HEAD,NODE_REC,EDGE_REC,RESTR_REC
import shortcut_search as fixed
OH=struct.Struct('<4sBBBB4B3BBhh4x');SC=struct.Struct('<HfB');ARC=struct.Struct('<bbIfIB')
def require(c,msg):
    if not c:raise ValueError(msg)
def cell(raw):
    _,_,_,y,x,n,m,b,r=GRAPH_HEAD.unpack_from(raw);off=GRAPH_HEAD.size
    nodes=[NODE_REC.unpack_from(raw,off+i*NODE_REC.size) for i in range(n)];off+=n*NODE_REC.size
    edges=[EDGE_REC.unpack_from(raw,off+i*EDGE_REC.size) for i in range(m)];off+=(m+b)*EDGE_REC.size
    out=[edges[v[2]:(nodes[i+1][2] if i+1<n else m)] for i,v in enumerate(nodes)]
    restr=collections.defaultdict(list)
    for i in range(r):
        u,f,t,k=RESTR_REC.unpack_from(raw,off+i*RESTR_REC.size);restr[u].append((f,t,k))
    return (y,x),nodes,out,restr

def audit(path,original):
    with zipfile.ZipFile(path) as z:
        cells=dict((k,(ns,o,r)) for k,ns,o,r in (cell(z.read(n)) for n in z.namelist() if n.startswith('core/g_') and n.endswith('.ntg')))
        inbound=collections.defaultdict(set);outbound=collections.defaultdict(set);boundary=collections.defaultdict(set);main_cross=set()
        for (y,x),(ns,out,restr) in cells.items():
            for i,es in enumerate(out):
                for e in es:
                    dy,dx,target=e[:3];w=e[10]
                    if dy or dx:
                        tk=(y+dy,x+dx);inbound[tk].add(target);outbound[(y,x)].add(i);main_cross.add(((y,x),i,tk,target,w))
        for k,(_,_,rs) in cells.items():
            for u in rs:
                if u in inbound[k] or u in outbound[k]:boundary[k].add(u)
        stats=collections.Counter();profiles=collections.Counter();arcs_seen=collections.defaultdict(set)
        for name in sorted(n for n in z.namelist() if n.startswith('core/') and n.endswith('.nto')):
            raw=z.read(name);h=OH.unpack_from(raw);y,x=h[-2:];profile=Path(name).name.split('_')[0]
            require(h[0]==b'NTO1' and h[1]==1 and profile in {'s0','sa','sb','sk'} and name==f'core/{profile}_{y}_{x}.nto' and len(raw)>=824,'NTO header '+name)
            pos=824;stats['files']+=1
            for i in range(100):
                off,length=struct.unpack_from('<II',raw,24+i*8)
                if not length:require(off==0,'NTO empty offset');continue
                require(off==pos and off+length<=len(raw),'NTO bounds '+name);pos+=length
                k=(y+i//10,x+i%10);require(k in cells,'NTO unknown cell');ns,out,rs=cells[k]
                n,sc,arc,nn,feat=struct.unpack_from('<IIIII',raw,off);p=off+20
                require(nn==len(ns) and n<=nn and length==20+n*12+(n+1)*8+sc*SC.size+arc*ARC.size,'NTO record size')
                nodes=struct.unpack_from(f'<{n}I',raw,p);p+=n*4
                require(list(nodes)==sorted(set(nodes)) and all(u<nn for u in nodes),'NTO node refs')
                for u in nodes:
                    require(struct.unpack_from('<ii',raw,p)==ns[u][:2],'NTO node position mismatch');p+=8
                fsc=struct.unpack_from(f'<{n+1}I',raw,p);p+=(n+1)*4;fx=struct.unpack_from(f'<{n+1}I',raw,p);p+=(n+1)*4
                require(fsc[0]==fx[0]==0 and fsc[-1]==sc and fx[-1]==arc and list(fsc)==sorted(fsc) and list(fx)==sorted(fx),'NTO index')
                for j,u in enumerate(nodes):
                    for l in range(fsc[j],fsc[j+1]):
                        v,cost,features=SC.unpack_from(raw,p+l*SC.size);require(v<n and nodes[v]!=u and math.isfinite(cost) and cost>=0,'NTO shortcut target/cost')
                        if u in boundary[k] or nodes[v] in boundary[k]:stats['shortcuts_touching_restricted_boundary']+=1
                p+=sc*SC.size
                for j,u in enumerate(nodes):
                    for l in range(fx[j],fx[j+1]):
                        dy,dx,t,cost,w,features=ARC.unpack_from(raw,p+l*ARC.size);target=(k[0]+dy,k[1]+dx)
                        require((k,u,target,t,w) in main_cross and math.isfinite(cost) and cost>=0,'NTO cross-edge not in main NTG')
                        arcs_seen[profile].add((k,u,target,t,w))
                stats['records']+=1;stats['shortcuts']+=sc;stats['cross_arcs']+=arc;profiles[profile]+=1
            require(pos==len(raw),'NTO trailing bytes')
        env={'heapq':heapq,'allowed':fixed.allowed,'feature':fixed.feature};exec(original.read_text(),env);old=env['shortcuts']
        probes=[]
        # Up to six deterministic entries per cell with relevant restrictions; length metric only.
        for k,(ns,out,rs) in sorted(cells.items()):
            if not rs or not inbound[k] or not outbound[k]:continue
            entries=sorted(inbound[k]);step=max(1,len(entries)//6);selected=entries[::step][:6];exits=outbound[k];ws=[[e[3] for e in es] for es in out]
            for entry in selected:
                a=old(out,rs,ws,entry,exits);b=fixed.shortcuts(out,rs,ws,entry,exits)
                differences=[{'exit':v,'old_cost':a.get(v,[None])[0],'new_cost':b.get(v,[None])[0]} for v in sorted(set(a)|set(b)) if a.get(v)!=b.get(v)]
                probes.append({'cell':k,'entry':entry,'exit_count':len(exits),'differences':differences})
        return {'status':'PASS_LAB_STRUCTURAL','publication_authorized':False,'statistics':dict(stats),'profile_record_counts':dict(profiles),'main_cross_edges':len(main_cross),'restricted_boundary_nodes':sum(map(len,boundary.values())),'restricted_boundary_cells':sum(bool(x) for x in boundary.values()),'unique_cross_arcs_by_profile':{k:len(v) for k,v in arcs_seen.items()},'length_only_probes':len(probes),'probes_with_differences':sum(bool(p['differences']) for p in probes),'changed_exit_cost_or_reachability':sum(len(p['differences']) for p in probes),'changed_probes':[p for p in probes if p['differences']],'limitations':['Length-only controlled metric; not exact production cost model','No boundary turn state in NTO1; D1 must enforce at runtime or disable unsafe shortcuts','Not proof of actual CLI unpack/legality']}
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('map',type=Path);a.add_argument('old',type=Path);a.add_argument('out',type=Path);p=a.parse_args();d=audit(p.map,p.old);p.out.write_text(json.dumps(d,indent=2));print({k:v for k,v in d.items() if k!='changed_probes'})
