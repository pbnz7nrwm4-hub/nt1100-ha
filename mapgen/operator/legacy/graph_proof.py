"""Independent NTG graph model: directed reachability and complete reference census.
Not native CLI, not a proof of OSM legality. No graph changes. No turn-rule bypass mode.
"""
import argparse,collections,csv,heapq,json,math,zipfile
from pathlib import Path
from beta_acceptance import GRAPH_HEAD,NODE_REC,EDGE_REC,RESTR_REC

def distance(a,b):return math.hypot((a[0]-b[0])*111320,(a[1]-b[1])*111320*math.cos(math.radians((a[0]+b[0])/2)))
def allowed(rules,previous,next_way):
    return previous is None or all(f!=previous or not ((k==1 and t==next_way) or (k==2 and t!=next_way)) for f,t,k in rules)
class Graph:
    def __init__(self,path):
        self.coords={};self.adj={};self.rules=collections.defaultdict(list);self.inc=collections.defaultdict(set);self.ways=set();self.cross=0;self.edges=0;self.duplicates=0
        with zipfile.ZipFile(path) as z:
            for name in sorted(z.namelist()):
                if not(name.startswith('core/g_') and name.endswith('.ntg')):continue
                raw=z.read(name);_,_,_,y,x,n,m,b,r=GRAPH_HEAD.unpack_from(raw)
                off=GRAPH_HEAD.size;nodes=[NODE_REC.unpack_from(raw,off+i*NODE_REC.size) for i in range(n)];off+=n*NODE_REC.size
                for i,(lat,lon,mi,bi) in enumerate(nodes):
                    node=(y,x,i);self.coords[node]=(lat/1e6,lon/1e6);self.adj[node]=[]
                    nm,nb=nodes[i+1][2:] if i+1<n else (m,b)
                    for j in (*range(mi,nm),*range(m+bi,m+nb)):
                        dy,dx,target,length,speed,cls,fl,surf,prio,curv,wid,i0,i1=EDGE_REC.unpack_from(raw,off+j*EDGE_REC.size)
                        dest=(y+dy,x+dx,target);self.adj[node].append((dest,wid,length,j<m,fl,cls));self.inc[dest].add(wid);self.ways.add(wid);self.edges+=1;self.cross+=bool(dy or dx)
                off+=(m+b)*EDGE_REC.size
                for i in range(r):
                    via,fr,to,kind=RESTR_REC.unpack_from(raw,off+i*RESTR_REC.size);self.rules[(y,x,via)].append((fr,to,kind))
        assert all(d in self.coords for edges in self.adj.values() for d,*_ in edges)
    def audit(self,bbox):
        bad=[];counts=collections.Counter();only_groups=collections.defaultdict(set)
        for node,rs in self.rules.items():
            lat,lon=self.coords[node];inc=self.inc[node];out={e[1] for e in self.adj[node]}
            for fr,to,k in rs:
                if k==2:only_groups[node,fr].add(to)
                if fr in inc and to in out:continue
                direction='both' if fr not in inc and to not in out else 'incoming' if fr not in inc else 'outgoing'
                # Presence on opposite direction is strong structural evidence, not proof of OSM error.
                s,w,n,e=bbox;outside=not(s<=lat<=n and w<=lon<=e)
                edge_distance=min(distance((lat,lon),(s,lon)),distance((lat,lon),(n,lon)),distance((lat,lon),(lat,w)),distance((lat,lon),(lat,e)))
                row={'node':node,'lat':lat,'lon':lon,'from_way_u32':fr,'to_way_u32':to,'kind':k,'missing':direction,'from_in':fr in inc,'from_out':fr in out,'to_in':to in inc,'to_out':to in out,'from_anywhere':fr in self.ways,'to_anywhere':to in self.ways,'outside_requested_bbox':outside,'bbox_edge_distance_m':round(edge_distance,1),'bbox_near_or_outside':outside or edge_distance<=500,'only_all_exits_blocked':k==2 and fr in inc and to not in out,'source_verdict':'UNRESOLVED_SOURCE_REQUIRED'}
                counts[direction]+=1;counts['outside_or_500m']+=row['bbox_near_or_outside'];counts['only_all_exits_blocked']+=row['only_all_exits_blocked'];bad.append(row)
        conflicts=[{'node':n,'from':f,'to':sorted(ts)} for (n,f),ts in only_groups.items() if len(ts)>1]
        return bad,dict(counts),conflicts
    def snap(self,p,road_bias=0):
        # Independent endpoint model: nearest node with outgoing edge; optional main-road preference.
        y,x=int(p[0]*10),int(p[1]*10);candidates=[]
        for n,c in self.coords.items():
            if abs(n[0]-y)>1 or abs(n[1]-x)>1 or not self.adj[n]:continue
            d=distance(c,p)
            if d<=1500:candidates.append((d,n))
        if not candidates:return None
        best=min(candidates)
        if road_bias:
            main=[(d,n) for d,n in candidates if any(e[5] not in (8,9,10) for e in self.adj[n]) and d<=best[0]+road_bias]
            if main:best=min(main)
        return best
    def route(self,s,t,all_side):
        # Dijkstra length only, no overlays; same encoded no/only and distance policy.
        # Uses directed edges and destination flag. Does not implement actual cost/nearest policy.
        if s==t:return {'status':'SAME_NODE','length_m':0,'settled':1,'trace':[]}
        p,q=self.coords[s],self.coords[t];start=(s,None);dist={start:0};parent={};heap=[(0,0,start)];serial=0;settled=0
        while heap:
            d,_,state=heapq.heappop(heap)
            if d!=dist[state]:continue
            u,prev=state;settled+=1
            if u==t:
                trace=[]
                while state!=start:
                    old,e=parent[state];trace.append({'from':old[0],'to':state[0],'way':e[1],'length_m':e[2],'main':e[3],'flags':e[4]});state=old
                return {'status':'REACHABLE_ENCODED_ONLY','length_m':d,'settled':settled,'trace':list(reversed(trace))}
            near=min(distance(self.coords[u],p),distance(self.coords[u],q))
            for e in self.adj[u]:
                v,w,l,main,flags,_=e
                if not all_side and not main and near>=8000:continue
                if flags&32 and near>=1000:continue
                if not allowed(self.rules.get(u,()),prev,w):continue
                st=(v,w if v in self.rules else None);nd=d+l
                if nd<dist.get(st,float('inf')):
                    dist[st]=nd;parent[st]=(state,e);serial+=1;heapq.heappush(heap,(nd,serial,st))
        return {'status':'UNREACHABLE_ENCODED_ONLY','settled':settled,'trace':[]}

def main():
    p=argparse.ArgumentParser();p.add_argument('map',type=Path);p.add_argument('baseline',type=Path);p.add_argument('out',type=Path);a=p.parse_args();a.out.mkdir(parents=True,exist_ok=True)
    g=Graph(a.map);bad,counts,conflicts=g.audit((49.7,18.6,50.4,19.65))
    with (a.out/'all-incomplete-references.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(bad[0]));w.writeheader();w.writerows(bad)
    rows=[]
    for c in json.loads(a.baseline.read_text())['cases']:
        if c['id'] not in {'only-01','only-08','only-09','random-08'}:continue
        result={'id':c['id'],'native_previous':c['native'],'gh_previous':c['gh_moto'],'modes':{}}
        for bias in (0,250):
            ss=g.snap(c['used_a']);tt=g.snap(c['used_b'],bias)
            if not ss or not tt:continue
            s,t=ss[1],tt[1]
            for all_side in (False,True):
                k=f'goal_bias_{bias}_all_side_{all_side}';r=g.route(s,t,all_side);r.update(start_node=s,goal_node=t,start_snap_m=round(ss[0],2),goal_snap_m=round(tt[0],2));result['modes'][k]=r
        if c['id'] in {'only-01','random-08'}:
            ss=g.snap(c['used_a'],400);tt=g.snap(c['used_b'],250)
            if ss and tt:
                for all_side in (False,True):
                    r=g.route(ss[1],tt[1],all_side);r.update(start_node=ss[1],goal_node=tt[1],start_snap_m=round(ss[0],2),goal_snap_m=round(tt[0],2));result['modes'][f'island_start_bias_400_all_side_{all_side}']=r
        rows.append(result)
    (a.out/'independent-routes.json').write_text(json.dumps(rows,indent=2));s={'nodes':len(g.coords),'edges':g.edges,'cross_cell_edges':g.cross,'restrictions':sum(map(len,g.rules.values())),'missing_references':len(bad),'counts':counts,'multiple_only_targets':conflicts,'source_legal_verdict':'NOT_ESTABLISHED','publication_authorized':False,'route_summary':[{**{'id':r['id']},'modes':{m:{k:v for k,v in x.items() if k!='trace'} for m,x in r['modes'].items()}} for r in rows]};(a.out/'graph-proof.json').write_text(json.dumps(s,indent=2));print(json.dumps(s,indent=2))
if __name__=='__main__':main()
