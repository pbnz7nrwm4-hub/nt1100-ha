"""Normative executable reference for MAP-D1 graph/2.0; stdlib only. Not a production router."""
import struct, json, hashlib, re, math, heapq
from pathlib import Path
H=struct.Struct('<4sBBHhhIIIII'); N=struct.Struct('<QiiII'); E=struct.Struct('<QQIIQhhIBBBBBBBBIIIII')
P=struct.Struct('<ii'); MH=struct.Struct('<4sBBHIIIIII'); G=struct.Struct('<QIIBBHII'); PAT=struct.Struct('<II'); ID=struct.Struct('<Q')
CH=struct.Struct('<4sBBHIIIqqI'); C=struct.Struct('<IIII'); I=struct.Struct('<qq'); A=struct.Struct('<QIBBH')
OH=struct.Struct('<4sBBHhhIIIII'); O=struct.Struct('<QQII')
CAPS=['graph.ntg2/1','graph.ntm2/1','graph.ntc2/1','routing.directed_edge_u64/1','routing.maneuver_automaton/1','routing.vehicle_auto_moto/1','routing.conditional_envelope/1','routing.destination_endpoint/1','routing.exact_context/1','installer.capability_gate/1']
OVERLAY_CAP='graph.nto2.witness/1'
CONTRACT='apex-map-d1-graph/2.0'
class DataError(ValueError): pass
class Unsupported(DataError): pass
class Illegal(DataError): pass

def require(v,msg):
    if not v: raise DataError(msg)
def read_header(data,fmt,magic):
    require(len(data)>=fmt.size,'truncated header')
    h=fmt.unpack_from(data)
    if h[:4]!=(magic,2,0,fmt.size): raise Unsupported('magic/version/header')
    return h[4:]
def section(data,off,fmt,n):
    require(0<=n<=100_000_000 and 0<=off<=len(data) and n<=(len(data)-off)//fmt.size,'section bounds')
    end=off+fmt.size*n
    return list(fmt.iter_unpack(data[off:end])),end
def finish(data,off): require(off==len(data),'trailing or missing bytes')
def slices(rows,first,count):
    require(0<=first<=len(rows) and 0<=count<=len(rows)-first,'slice bounds'); return rows[first:first+count]
def mask(m): require(m in (0,1,2,3),'unknown profile mask')
def sha(data): return hashlib.sha256(data).hexdigest()
def digest_inventory(rows):
    return sha(''.join(f'{r["path"]}\0{r["sha256"]}\n' for r in sorted(rows,key=lambda x:x['path'])).encode('utf-8'))
def pack_header(fmt,magic,*args): return fmt.pack(magic,2,0,fmt.size,*args)
def cell_bytes(lat,lon,nodes,edges,points,names=b''):
    return pack_header(H,b'NTG2',lat,lon,len(nodes),len(edges),len(points),len(names),0)+b''.join(N.pack(*x) for x in nodes)+b''.join(E.pack(*x) for x in edges)+b''.join(P.pack(*x) for x in points)+names
def man_bytes(groups,patterns,refs):
    return pack_header(MH,b'NTM2',len(groups),len(patterns),len(refs),0,0,0)+b''.join(G.pack(*x) for x in groups)+b''.join(PAT.pack(*x) for x in patterns)+b''.join(ID.pack(x) for x in refs)
def cond_bytes(conditions,intervals,access,start,end):
    return pack_header(CH,b'NTC2',len(conditions),len(intervals),len(access),start,end,0)+b''.join(C.pack(*x) for x in conditions)+b''.join(I.pack(*x) for x in intervals)+b''.join(A.pack(*x) for x in access)
def ov_bytes(lat,lon,records,refs):
    return pack_header(OH,b'NTO2',lat,lon,len(records),len(refs),0,0,0)+b''.join(O.pack(*x) for x in records)+b''.join(ID.pack(x) for x in refs)

def check_manifest(root,caps):
    root=Path(root); m=json.loads((root/'manifest.json').read_text());
    require(m['schema']=='apex-map-graph-manifest/2' and m['graph_contract']==CONTRACT and m['version']==2,'manifest version')
    require(m['publication_authorized'] is False and m['integration_authorized'] is False,'fixture authorizations must be false')
    require(m['role']=='SYNTHETIC_FIXTURE','reference accepts fixtures only')
    req=m['required_capabilities']; require(isinstance(req,list) and len(req)==len(set(req)) and set(CAPS)<=set(req),'missing requirements')
    if caps.get('schema')!='apex-map-d1-runtime-capabilities/1' or CONTRACT not in caps.get('graph_contracts',[]): raise Unsupported('contract unavailable')
    if any(caps.get('features',{}).get(k)!='SUPPORTED' for k in req): raise Unsupported('capability missing')
    inv=m['graph_files']; paths=set()
    for r in inv:
        name=r['path']; require(isinstance(name,str) and re.fullmatch(r'core/(?:g_-?\d+_-?\d+\.ntg2|o_-?\d+_-?\d+\.nto2|maneuvers\.ntm2|conditions\.ntc2)',name) and name not in paths,'unsafe/duplicate path'); paths.add(name)
        f=root/name; require(f.is_file() and not f.is_symlink(),'missing graph file'); b=f.read_bytes(); require(len(b)==r['bytes'] and sha(b)==r['sha256'],'inventory mismatch')
    require(paths=={p.relative_to(root).as_posix() for p in (root/'core').iterdir() if p.suffix in ('.ntg2','.nto2','.ntm2','.ntc2')},'unlisted graph files')
    require(not any(p.suffix in ('.ntg','.nto') for p in (root/'core').rglob('*')),'legacy graph mixed')
    require(m['graph_generation_id']==digest_inventory(inv),'generation mismatch')
    require(any(p.endswith('.ntg2') for p in paths) and {'core/maneuvers.ntm2','core/conditions.ntc2'}<=paths,'incomplete graph')
    require((OVERLAY_CAP in req)==any(p.endswith('.nto2') for p in paths),'overlay requirement mismatch')
    return m

class Graph:
    def __init__(self,root,caps):
        root=Path(root); self.manifest=check_manifest(root,caps); self.nodes={}; self.edges={}; self.out={}; self.groups=[]; self.conditions={}; self.access={}; self.overlays={}; self.start_index={}
        for p in sorted((root/'core').glob('*.ntg2')): self._cell(p)
        require(sorted(self.edges)==list(range(1,len(self.edges)+1)),'edge ids not dense')
        keys=[self.edges[e]['key'] for e in sorted(self.edges)]; require(keys==sorted(keys) and len(set(keys))==len(keys),'edge identity ordering')
        for e in self.edges.values():
            require(e['to'] in self.nodes and self.nodes[e['to']][:2]==e['target_cell'],'dangling target/cell'); require(e['shape'][0]==self.nodes[e['from']][2:] and e['shape'][-1]==self.nodes[e['to']][2:],'shape endpoint mismatch')
        self._conditions(root/'core/conditions.ntc2'); require(list(self.coverage)==self.manifest['condition_coverage_utc'],'coverage mismatch'); self._maneuvers(root/'core/maneuvers.ntm2')
        for p in sorted((root/'core').glob('*.nto2')): self._overlay(p)
    def _cell(self,p):
        b=p.read_bytes(); lat,lon,nn,ne,np,ns,z=read_header(b,H,b'NTG2'); require(z==0 and p.name==f'g_{lat}_{lon}.ntg2','cell header/name');
        nodes,off=section(b,H.size,N,nn); edges,off=section(b,off,E,ne); points,off=section(b,off,P,np); require(ns<=len(b)-off,'name pool bounds'); names=b[off:off+ns]; finish(b,off+ns)
        next_e=0; last=0; next_p=0; next_name=0
        for nid,la,lo,first,degree in nodes:
            require(nid>last and nid not in self.nodes and (la//100000,lo//100000)==(lat,lon) and -90_000_000<=la<=90_000_000 and -180_000_000<=lo<=180_000_000,'node id/cell'); last=nid
            require(first==next_e,'edge range gap'); next_e+=degree; self.nodes[nid]=(lat,lon,la,lo); self.out[nid]=[]
            last_edge=0
            for row in slices(edges,first,degree):
                eid,way,i0,i1,to,tl,tn,length,speed,cls,flags,surf,prio,curv,am,dm,sp,sc,no,nl,r=row
                mask(am); mask(dm); require(dm&~am==0 and eid>last_edge and eid not in self.edges and way>0 and i0!=i1 and length>0 and 5<=speed<=140 and 1<=cls<=15 and flags&32==0 and bool(flags&8)==(i1<i0) and surf<=3 and 1<=prio<=100 and curv<=250 and r==0,'bad edge fields'); last_edge=eid
                require(sp==next_p and sc>=2 and no==next_name,'pool ordering'); shape=slices(points,sp,sc); raw=slices(names,no,nl); next_p+=sc; next_name+=nl; name=raw.decode('utf-8','strict'); require('\0' not in name,'name NUL')
                require(all(-90_000_000<=a<=90_000_000 and -180_000_000<=o<=180_000_000 for a,o in shape),'shape coord')
                self.edges[eid]={'key':(way,i0,i1,nid,to),'from':nid,'to':to,'target_cell':(tl,tn),'length':length,'access':am,'destination':dm,'shape':shape,'name':name,'speed':speed}; self.out[nid].append(eid)
        require(next_e==ne and next_p==np and next_name==ns,'unreferenced data')
    def _conditions(self,p):
        b=p.read_bytes(); nc,ni,na,start,end,z=read_header(b,CH,b'NTC2'); require(z==0 and start<end,'bad coverage'); self.coverage=(start,end)
        cs,off=section(b,CH.size,C,nc); ints,off=section(b,off,I,ni); rows,off=section(b,off,A,na); finish(b,off); n=0
        for j,(cid,kind,first,count) in enumerate(cs,1):
            require(cid==j and kind in (1,2) and first==n and (kind!=2 or count==0),'condition header'); n+=count; iv=slices(ints,first,count); prev=start
            for a,b in iv: require(prev<=a<b<=end,'interval bounds/overlap'); prev=b
            self.conditions[cid]=(kind,iv)
        require(n==ni,'unused intervals'); prev=None
        for eid,cid,m,effect,z in rows:
            mask(m); key=(eid,cid,m,effect); require(eid in self.edges and cid in self.conditions and m and effect in (0,1,2) and z==0 and (prev is None or prev<key),'bad access rule'); prev=key; self.access.setdefault(eid,[]).append((cid,m,effect))
    def _maneuvers(self,p):
        b=p.read_bytes(); ng,np,nr,z1,z2,z3=read_header(b,MH,b'NTM2'); require(not(z1 or z2 or z3),'maneuver reserved'); gs,off=section(b,MH.size,G,ng); ps,off=section(b,off,PAT,np); rs,off=section(b,off,ID,nr); finish(b,off); n=0; er=0; previous_key=None
        for j,(relation,gid,cid,m,kind,z,first,count) in enumerate(gs,1):
            mask(m); require(relation and gid==j and (cid==0 or cid in self.conditions) and m and kind in (1,2,3) and z==0 and first==n and count,'bad group'); n+=count; seqs=[]
            for k,(i,l) in enumerate(slices(ps,first,count)):
                require(i==er and l>=(1 if kind==3 else 2) and l<=65535,'pattern length'); er+=l; seq=tuple(x[0] for x in slices(rs,i,l)); require(all(x in self.edges for x in seq),'unknown maneuver edge'); self.contiguous(seq); seqs.append(seq)
            require(seqs==sorted(set(seqs)),'pattern order/duplicate');
            if kind==2: require(not any(a!=b and b[:len(a)]==a for a in seqs for b in seqs),'ONLY prefix ambiguity')
            key=(relation,kind,cid,m,tuple(seqs)); require(previous_key is None or previous_key<key,'group order/duplicate'); previous_key=key
            self.groups.append((relation,cid,m,kind,tuple(seqs)))
            for e in set(s[0] for s in seqs): self.start_index.setdefault(e,[]).append(j-1)
        require(n==np and er==nr,'unused maneuver records')
    def contiguous(self,seq):
        require(all(self.edges[a]['to']==self.edges[b]['from'] for a,b in zip(seq,seq[1:])),'noncontiguous witness')
    def _overlay(self,p):
        b=p.read_bytes(); lat,lon,ns,nr,z1,z2,z3=read_header(b,OH,b'NTO2'); require(not(z1 or z2 or z3) and p.name==f'o_{lat}_{lon}.nto2','overlay header'); rows,off=section(b,OH.size,O,ns); refs,off=section(b,off,ID,nr); finish(b,off); n=0; prev=None
        for a,b,i,l in rows:
            require(i==n and 2<=l<=65535 and a in self.nodes and b in self.nodes and self.nodes[a][:2]==(lat,lon),'shortcut record'); n+=l; seq=tuple(x[0] for x in slices(refs,i,l)); require(all(x in self.edges for x in seq),'shortcut unknown edge'); self.contiguous(seq); require(self.edges[seq[0]]['from']==a and self.edges[seq[-1]]['to']==b,'shortcut endpoints'); key=(a,b,seq); require(prev is None or prev<key,'shortcut order'); prev=key; self.overlays.setdefault(a,[]).append(seq)
        require(n==nr,'unused shortcut edges')
    def query(self,profile,start,end):
        if profile not in (1,2): raise Unsupported('explicit AUTO or MOTO required')
        if not(isinstance(start,int) and isinstance(end,int) and self.coverage[0]<=start<end<=self.coverage[1] and end-start<=86400): raise Unsupported('conditional time coverage')
        return Query(self,profile,start,end)

class Query:
    def __init__(self,g,p,start,end): self.g=g; self.p=p; self.start=start; self.end=end; self.modes={}
    def active(self,cid):
        if cid==0:return True
        kind,iv=self.g.conditions[cid]; return kind==2 or any(a<self.end and b>self.start for a,b in iv)
    def mode(self,eid):
        if eid in self.modes:return self.modes[eid]
        e=self.g.edges[eid]; base=0 if not e['access']&self.p else 2 if e['destination']&self.p else 1
        rs=[x for x in self.g.access.get(eid,[]) if x[1]&self.p]; pts={self.start,self.end}
        for cid,_,effect in rs:
            kind,iv=self.g.conditions[cid]
            for a,b in iv:
                if a<self.end and b>self.start:pts.update((max(a,self.start),min(b,self.end)))
        rank={0:0,2:1,1:2}; result=1; ps=sorted(pts)
        for t in ps[:-1]:
            known=[]; unknown=[]
            for cid,_,effect in rs:
                kind,iv=self.g.conditions[cid]
                if kind==2:
                    if effect!=1: unknown.append(effect)
                elif any(a<=t<b for a,b in iv):known.append(effect)
            effective=min(known,key=rank.get) if known else base
            result=min([result,effective,*unknown],key=rank.get)
        self.modes[eid]=result; return result
    def step(self,state,eid):
        """state is sorted set of (group, tuple of (pattern,next index)); no state reset at cells."""
        g=self.g; out=set()
        for gid,active in state:
            _,_,_,kind,seqs=g.groups[gid]
            if kind==3 and not active: raise Illegal('ONLY_DEAD')
            advanced=[]; complete=False
            for i,n in active:
                s=seqs[i]
                if s[n]==eid:
                    if n+1==len(s):complete=True
                    else:advanced.append((i,n+1))
            if kind==1 and complete:raise Illegal('NO')
            if kind in (2,3) and not complete and not advanced:raise Illegal('ONLY')
            if kind==2 and complete:continue
            if kind==3 and complete:out.add((gid,()))
            elif advanced:out.add((gid,tuple(advanced)))
        for gid in g.start_index.get(eid,[]):
            _,cid,m,kind,seqs=g.groups[gid]
            if not m&self.p or not self.active(cid):continue
            hits=tuple((i,1) for i,s in enumerate(seqs) if s[0]==eid and len(s)>1)
            if kind==3 and any(s==(eid,) for s in seqs):out.add((gid,()))
            if hits:out.add((gid,hits))
        return tuple(sorted(out))
    def advance(self,node,state,phase,eid,start_dest=False,goal_dest=False):
        e=self.g.edges[eid];
        if e['from']!=node:raise Illegal('discontinuous')
        m=self.mode(eid)
        if m==0:raise Illegal('access')
        # phase 0 = initial destination prefix, 1 = ordinary, 2 = terminal destination suffix
        if m==2:
            if phase==0 and start_dest:pass
            elif goal_dest:phase=2
            else:raise Illegal('destination')
        else:
            if phase==2:raise Illegal('destination through')
            phase=1
        return e['to'],self.step(state,eid),phase
    def replay(self,start,seq,goal=None,start_dest=False,goal_dest=False,state=(),phase=None):
        n=start; phase=(0 if start_dest else 1) if phase is None else phase
        for eid in seq:n,state,phase=self.advance(n,state,phase,eid,start_dest,goal_dest)
        if goal is not None and n!=goal:raise Illegal('wrong goal')
        return n,state,phase
    def route(self,start,goal,overlay=True,start_dest=False,goal_dest=False):
        # exact product graph, weight=length for fixtures only; macro edges are optional accelerators
        initial=(start,(),0 if start_dest else 1); heap=[(0,(),initial)]; best={initial:(0,())}
        while heap:
            cost,seq,k=heapq.heappop(heap)
            if best[k]!=(cost,seq):continue
            node,st,ph=k
            if node==goal:return cost,seq
            candidates=[(e,) for e in self.g.out[node]]
            if overlay:candidates+=self.g.overlays.get(node,[])
            for path in candidates:
                try:new=self.replay(node,path,start_dest=start_dest,goal_dest=goal_dest,state=st,phase=ph)
                except Illegal:continue
                nc=cost+sum(self.g.edges[e]['length'] for e in path); ns=seq+path
                if new not in best or (nc,ns)<best[new]:best[new]=(nc,ns);heapq.heappush(heap,(nc,ns,new))
        return None
