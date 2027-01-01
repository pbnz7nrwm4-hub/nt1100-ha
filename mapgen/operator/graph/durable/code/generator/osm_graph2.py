"""OSM XML -> frozen Graph 2.0 IR. No graph identity derived from coordinates.
Unknown/unproven restrictions are explicit blockers; no automatic removal.
This compiler is for isolated regional lab builds, never installs maps.
"""
import argparse,collections,csv,datetime as dt,hashlib,json,math,re,sys,xml.etree.ElementTree as ET
from pathlib import Path
from zoneinfo import ZoneInfo
from access_policy import policy, directional_value, one_way, ALLOW,DENY,DEST,PROFILES,nonmotor_default_closed,mpf_mapping_candidate,mpf_class_closed,motor_scope,MPF_NONMOTOR,MPF_MOTOR_GRANTS,MPF_HARD_CLOSED
from physical_policy import physical, LIMITS, PROFILE_ENVELOPES, mpf04_unknown_static_bound
from lane_policy import lane_access
from conditional import Conditions,split_clauses,merge,subtract
from compile_graph2 import emit,Graph,CAPS,OVERLAY_CAP,CONTRACT
CLASSES={'motorway':1,'trunk':2,'primary':3,'secondary':4,'tertiary':5,'unclassified':6,'residential':7,'service':8,'track':9,'living_street':10,'motorway_link':11,'trunk_link':12,'primary_link':13,'secondary_link':14,'tertiary_link':15}
def graph_class(t):
    if mpf_mapping_candidate(t):return 8
    return CLASSES.get(t.get('highway'))

KMH={1:100,2:70,3:65,4:60,5:50,6:30,7:30,8:20,9:15,10:5,11:70,12:65,13:60,14:50,15:40}
PAVED={'asphalt','concrete','concrete:plates','concrete:lanes','paved','paving_stones','sett','cobblestone','metal','wood'}
GRAVEL={'gravel','fine_gravel','compacted','pebblestone'};DIRT={'unpaved','dirt','ground','grass','sand','mud','earth','woodchips','rock','unhewn_cobblestone'}
RESTR={'no_u_turn','no_left_turn','no_right_turn','no_straight_on','no_entry','no_exit','only_straight_on','only_right_turn','only_left_turn','only_u_turn'}
SETTS={'paving_stones','sett','cobblestone'}
# Węzły, które nie są przeszkodą: bez flagi 128, za którą rdzeń liczy odcinek 20 razy drożej. Dostęp (maska) liczy się jak dotąd.
NOT_AN_OBSTACLE={'toll_booth','entrance','cattle_grid'}
UNRELATED={'hgv','goods','bus','psv','tourist_bus','hazmat','bicycle','foot','horse','moped','mofa','agricultural','emergency','taxi','motorhome','caravan','trailer'}
CAP={'schema':'apex-map-d1-runtime-capabilities/1','graph_contracts':[CONTRACT],'features':{k:'SUPPORTED' for k in CAPS+[OVERLAY_CAP]}}

def tags(el):return {x.attrib['k']:x.attrib['v'] for x in el.findall('tag')}
def read_xml(file,versions=None, *, storage=None):
    # versions: optional dict filled with (kind,id)->OSM version for SR keys (absent attribute = None).
    make = dict if storage is None else storage.mapping
    nodes=make();ways=make();rels=make();barriers=make();root=None
    for event,e in ET.iterparse(file,events=('start','end')):
        if root is None:root=e
        if event!='end' or e.tag not in ('node','way','relation'):continue
        i=int(e.attrib['id'])
        if i<=0:raise ValueError('nonpositive OSM id')
        t=tags(e)
        if versions is not None and e.tag in ('way','relation'):
            v=e.attrib.get('version');versions[(e.tag,i)]=int(v) if v is not None and v.isdigit() else None
        if e.tag=='node':
            if i in nodes:raise ValueError('duplicate OSM node')
            nodes[i]=(round(float(e.attrib['lat'])*1e6),round(float(e.attrib['lon'])*1e6))
            if 'barrier' in t or any(k.split(':')[0] in ('access','vehicle','motor_vehicle','motorcar','motorcycle',*LIMITS) for k in t):barriers[i]=t
        elif e.tag=='way':
            if i in ways:raise ValueError('duplicate OSM way')
            ways[i]=([int(x.attrib['ref']) for x in e.findall('nd')],t)
        elif t.get('type','').startswith('restriction'):
            if i in rels:raise ValueError('duplicate OSM relation')
            rels[i]=([(x.attrib['type'],int(x.attrib['ref']),x.attrib['role']) for x in e.findall('member')],t)
        root.clear()
    return nodes,ways,rels,barriers

def distance(a,b):return math.hypot((b[0]-a[0])*0.11054,(b[1]-a[1])*0.11132*math.cos(math.radians((a[0]+b[0])/2e6)))
def surface(t):
    s=t.get('surface','')
    if t.get('tracktype') in ('grade3','grade4','grade5') or s in DIRT:return 2
    if s in GRAVEL:return 1
    return 0 if s in PAVED else 3

def speed(t,cls,s,direction):
    raw=t.get('maxspeed:'+direction,t.get('maxspeed',''));m=re.fullmatch(r'(\d+(?:\.\d+)?)\s*(mph|km/h)?',raw.strip());v=KMH[cls]
    if m:v=.9*float(m[1])*(1.609344 if m[2]=='mph' else 1)
    if cls==1:v=min(v,130)
    # OF12 (31.12.2026): brak tagu surface (3) to zwykła droga utwardzona, jak w silniku tras i build_map.py do 7.12; wolna jest tylko polna (klasa 9).
    # Limit 40 km/h dla każdej „nieznanej” zwalniał kawałki autostrad i co drugą ulicę.
    if s in (1,2) or s==3 and cls==9:v=min(v,40)
    # Kostka (1.01.2027, Adrian po przeglądzie ustawień): bez znaku jak w silniku tras (GraphHopper CarAverageSpeedParser: zła nawierzchnia = 30); ze znakiem liczy się znak.
    if not m and t.get('surface','').split(':')[0] in SETTS:v=min(v,30)
    return max(5,min(140,round(v)))

def access_effect(v):
    if v in ALLOW:return 1
    if v in DEST:return 2
    if v in DENY:return 0
    raise ValueError('unknown access effect '+v)

def profile_value(t,profile):
    for k in ('restriction:'+profile,'restriction:motor_vehicle','restriction:vehicle','restriction'):
        if k in t:return t[k],k
    return None,None

def scopekeys(profile,direction):
    return [k for base in (profile,'motor_vehicle','vehicle','access') for k in (base+':'+direction,base)]

def dirkeys(profile):return ['oneway:'+profile,'oneway:motor_vehicle','oneway:vehicle','oneway']

def conditional_for(t,keys,static_key,with_key=False):
    # First applicable key per specificity. Multiple conditional keys or lower-specificity
    # condition that would change a more-specific unconditional value require explicit review.
    found=[]
    for k in keys:
        variants=[k+':conditional']
        if k.endswith((':forward',':backward')):
            b,d=k.rsplit(':',1);variants.append(b+':conditional:'+d)
        for v in variants:
            if v in t:found.append((k,t[v]))
    if not found:return None
    if len(found)>1:raise ValueError('multiple applicable conditional keys')
    k,raw=found[0]
    if static_key in keys and keys.index(k)>keys.index(static_key):raise ValueError('conditional below specific static key')
    return (k,raw) if with_key else raw

def static_denial(t,prof,direction):
    raw,key=directional_value(t,prof,direction)
    ow,owkey=one_way(t,prof);sign=1 if direction=='forward' else -1
    # Inspect any conditional under applicable scopes, even unsupported variants.
    # Lane/physical conditions cannot by themselves grant a way-level permission.
    scopes={prof,'motor_vehicle','vehicle','access'}
    if raw in DENY and not any(k.split(':')[0] in scopes and 'conditional' in k.split(':') for k in t):
        return {'reason':'EXPLICIT_DENY_NO_ACCESS_CONDITION','key':key,'value':raw}
    if ow in (-1,1) and ow!=sign and not any(k.split(':')[0]=='oneway' and 'conditional' in k.split(':') for k in t):
        return {'reason':'FIXED_OPPOSING_DIRECTION','key':owkey,'value':ow}
    return None

def barrier_mode(t,prof,direction):
    limit,receipt=physical(t,prof,direction);val,key=directional_value(t,prof,direction);kind=t.get('barrier')
    if val in DENY:return 'CLOSED','EXPLICIT_DENY',receipt
    if t.get('locked') in ('yes','true','1'):return 'CLOSED','EXPLICIT_LOCKED',receipt
    if t.get('locked') not in (None,'no','false','0'):return 'UNKNOWN','UNKNOWN_LOCK_STATE',receipt
    if limit=='CLOSED':return 'CLOSED','PHYSICAL_LIMIT_CLOSED',receipt
    if limit=='UNKNOWN' or any('conditional' in k or 'lanes' in k.split(':') for k in t):return 'UNKNOWN','UNRESOLVED_LIMIT_OR_CONDITION',receipt
    if val is not None and val not in ALLOW|{'destination'}:return 'UNKNOWN','UNKNOWN_ACCESS',receipt
    # Public passage at an ordinary toll booth, entrance or cattle grid; other barriers need explicit evidence.
    # No automatic access to an unsigned gate, kerb, bollard, wall, or barrier=yes.
    if kind in ('block','wall','fence','jersey_barrier','debris','log','planter','chain','cycle_barrier'):
        return 'UNKNOWN','UNMODELED_PHYSICAL_BARRIER',receipt
    if kind=='height_restrictor' and not any(x['key'].split(':')[0]=='maxheight' and x['reason']=='WITHIN_LAB_ENVELOPE' for x in receipt):
        return 'UNKNOWN','MISSING_HEIGHT_EVIDENCE',receipt
    if kind and kind not in ('entrance','toll_booth','cattle_grid','height_restrictor') and val not in ALLOW|{'destination'}:
        return 'UNKNOWN','NO_BARRIER_ACCESS_EVIDENCE',receipt
    if kind=='bollard' and val not in ALLOW|{'destination'}:return 'UNKNOWN','NO_BARRIER_ACCESS_EVIDENCE',receipt
    return ('DESTINATION' if val=='destination' else 'PASS'),'DOCUMENTED_ACCESS_OR_NONBLOCKING_CLASS',receipt

GLOBAL_WAY_UNRESOLVED=('UNMODELED_ACCESS_TAGS','UNMODELED_PHYSICAL_OR_CLASS')
def bit_unresolved(why,prof):
    # RCC-01/02: a profile bit is unresolved when its own base access, direction, lane, physical limit or
    # conditional is unproven, or when a way-level reason (unmodeled access tags / class) covers every profile.
    return any(x.split(':')[0] in ('UNKNOWN_BASE_ACCESS_OR_DIRECTION','UNMODELED_LANE_ACCESS','UNMODELED_PHYSICAL_LIMIT','CONDITIONAL_CONFLICT') and x.split(':')[1:2]==[prof] for x in why) or any(x.split(':')[0] in GLOBAL_WAY_UNRESOLVED for x in why)

def exact_no_via_chain(mem,ways):
    if any(typ!='way' or role not in ('from','via','to') or w not in ways for typ,w,role in mem):return None
    fr=[w for typ,w,r in mem if r=='from'];vs=[w for typ,w,r in mem if r=='via'];to=[w for typ,w,r in mem if r=='to']
    if len(fr)!=1 or len(to)!=1 or not vs:return None
    ids=fr+vs+to
    if len(set(ids))!=len(ids):return None
    joins=[]
    for a,b in zip(ids,ids[1:]):
        x,y=ways[a][0],ways[b][0];common=set(x)&set(y)
        if len(common)!=1:return None
        n=next(iter(common))
        if x.count(n)!=1 or y.count(n)!=1:return None
        joins.append(n)
    if any(a==b for a,b in zip(joins,joins[1:])):return None
    return ids,joins


def redundant_unroled_no_members(mem,t,ways):
    # Only redundant copies of all three already explicitly assigned objects.
    # No extra object, missing role, multi-member rule, conditional or override.
    if t.get('type')!='restriction' or t.get('restriction') not in ('no_left_turn','no_right_turn','no_straight_on'):return None
    if any(k.startswith('restriction:') for k in t):return None
    explicit=[m for m in mem if m[2]];blank=[m for m in mem if not m[2]]
    if len(explicit)!=3 or len(blank)!=3:return None
    if {(a,r) for a,_,r in explicit}!={('way','from'),('way','to'),('node','via')}:return None
    if len({(a,n) for a,n,_ in explicit})!=3 or sorted((a,n) for a,n,_ in blank)!=sorted((a,n) for a,n,_ in explicit):return None
    via=next(n for a,n,r in explicit if r=='via')
    if any(w not in ways or ways[w][0].count(via)!=1 for a,w,r in explicit if a=='way'):return None
    return explicit


class Compiler:
    def __init__(self,nodes,ways,rels,barriers,conditions, *, edge_storage=None):
        self.nodes,self.ways,self.rels,self.barriers,self.c=nodes,ways,rels,barriers,conditions
        self.sr_modes={};self.sr_barrier={}
        self.edges=[];self.byway=collections.defaultdict(list);self.byout=collections.defaultdict(list);self.byin=collections.defaultdict(list);self.source_incident=collections.defaultdict(set);self.opening_grants=set();self.groups=[];self.access=[];self.ledger=[];self.blockers=[];self.relation_results={};self.potential={};self.blocked_ways=set();self.blocked_nodes=set();self.barrier_receipts={}
        # RCC-01/02: per directed edge source evidence kept separately from the emitted candidate mask:
        # label -> (pre-barrier potential bits, unresolved bits, unknown-reopening bits, ((node,bit,state,reason),...))
        self.edge_source={};self.sr_candidate_bits=set();self.barrier_evidence=[]
        self._edge_storage=edge_storage
        self._way_cache=collections.OrderedDict() if edge_storage is not None else None
        if edge_storage is not None:
            self.edges=edge_storage
            self.byway=edge_storage.byway;self.byout=edge_storage.byout;self.byin=edge_storage.byin
            self.potential=edge_storage.potential;self.edge_source=edge_storage.edge_source
            if hasattr(edge_storage.owner,"ledger"):self.ledger=edge_storage.owner.ledger()

    def record(self,kind,id,status,**kw):
        row={'kind':kind,'id':id,'status':status,**kw};self.ledger.append(row)
        if status.startswith('BLOCK'):
            self.blockers.append(row)
            if kind=='way':self.blocked_ways.add(id)
            if kind=='node':self.blocked_nodes.add(id)
        return row
    def way_access(self,w,t,direction,reopen=None):
        # The policy is a function of the exact ordered tags and direction;
        # condition IDs belong to this Compiler instance. Cache only the NI
        # storage path, and return fresh lists/sets to avoid mutable aliasing.
        if self._way_cache is None:
            return self._way_access(w,t,direction,reopen)
        key=(tuple(t.items()),direction)
        if key in self._way_cache:
            am,dm,rr,pm,why,extra=self._way_cache[key]
            self._way_cache.move_to_end(key)
        else:
            extra=set()
            am,dm,rr,pm,why=self._way_access(w,t,direction,extra)
            rr,why,extra=tuple(rr),tuple(why),frozenset(extra)
            self._way_cache[key]=(am,dm,rr,pm,why,extra)
            if len(self._way_cache)>8192:self._way_cache.popitem(last=False)
        if reopen is not None:reopen.update(extra)
        return am,dm,list(rr),pm,list(why)
    def _way_access(self,w,t,direction,reopen=None):
        # reopen (RCC-01): optional set receiving profile bits whose closure could be lifted by an
        # unparseable conditional grant. Never a grant; only prevents a proof of permanent closure.
        p=policy(t,mpf=True);sign=1 if direction=='forward' else -1;am=dm=0;rules=[];potential=0;why=[]
        # Unmodeled lane-specific access and direction cannot silently open a road.
        allowed_cond=set()
        for _,prof in PROFILES:
            for k in scopekeys(prof,'forward')+scopekeys(prof,'backward')+dirkeys(prof):
                allowed_cond.add(k+':conditional')
                if k.endswith((':forward',':backward')):
                    b,d=k.rsplit(':',1);allowed_cond.add(b+':conditional:'+d)
        unknown_keys=[k for k in t if k.split(':')[0] in ('access','vehicle','motor_vehicle','motorcar','motorcycle','oneway') and (('conditional' in k and k not in allowed_cond and k.split(':')[1] not in UNRELATED) )]
        if unknown_keys:return 0,0,[],0,['UNMODELED_ACCESS_TAGS:'+','.join(sorted(unknown_keys))]
        hard= 'CLASS_MAPPING_REQUIRED' in p['blockers'] or t.get('service')=='emergency_access' or t.get('highway') in MPF_HARD_CLOSED
        if hard:
            if 'CLASS_MAPPING_REQUIRED' in p['blockers']:why.append('UNMODELED_PHYSICAL_OR_CLASS')
            return 0,0,[],0,why
        for bit,prof in PROFILES:
            # A static explicit denial is sufficient even if clearance or lane metadata
            # is incomplete. Never use it when an applicable access condition exists.
            # Likewise a fixed opposing direction cannot acquire access from a way rule.
            denial=static_denial(t,prof,direction)
            if denial:continue
            lane,lr=lane_access(t,prof,direction)
            if lane=='UNKNOWN':why.append('UNMODELED_LANE_ACCESS:'+prof);continue
            if lane=='CLOSED':continue
            limit,_=physical(t,prof,direction)
            if limit!='PASS':
                if limit=='UNKNOWN':why.append('UNMODELED_PHYSICAL_LIMIT:'+prof)
                continue # conditional access cannot reopen physical closure
            # Resolve access independently of direction, then combine conditional intervals.
            raw,key=directional_value(t,prof,direction);ow,owkey=one_way(t,prof)
            static=next(x for x in p['evidence'] if x['profile']==prof and x['direction']==direction)
            # Compute base class/access without directional overrides by making oneway=no for this profile.
            # OF13 (31.12.2026): the limits were judged above on the real direction (limit=='PASS'); with oneway=no a limit per lane
            # (maxwidth:lanes) became unknown and closed the whole road, among them the A4 at Gliwice and Wrocław.
            tmp={k:v for k,v in t.items() if k.split(':')[0] not in LIMITS};tmp['oneway:'+prof]='no';a=policy(tmp,mpf=True)[direction];base_a=2 if a['destination_mask']&bit else 1 if a['access_mask']&bit else 0
            base_d=ow is not None and (ow==0 or ow==sign)
            base=base_a if base_d else 0
            if lane=='DESTINATION' and base:base=2
            if static['reason'] in ('UNKNOWN_ACCESS','UNKNOWN_DIRECTION','CLASS_MAPPING_REQUIRED') or ow is None or (raw is not None and raw not in ALLOW|DENY|DEST):why.append('UNKNOWN_BASE_ACCESS_OR_DIRECTION:'+prof)
            if base:am|=bit
            if base==2:dm|=bit
            try:
                ar_pair=conditional_for(t,scopekeys(prof,direction),key,with_key=True);ar_key,ar=ar_pair if ar_pair else (None,None);dr=conditional_for(t,dirkeys(prof),owkey)
                aa=[];dd=[];unknown=[]
                for typ,text,basev,arr in [('access',ar,base_a,aa),('direction',dr,int(base_d),dd)]:
                    if not text:continue
                    for value,expr in split_clauses(text):
                        if typ=='access':
                            eff=access_effect(value)
                            if t.get('highway') in MPF_NONMOTOR and eff:
                                # A generic conditional cannot establish explicit motor permission.
                                if not motor_scope(ar_key) or value not in MPF_MOTOR_GRANTS:eff=0

                        elif value in ('yes','1','true'):eff=int(sign==1)
                        elif value=='-1':eff=int(sign==-1)
                        elif value in ('no','0','false'):eff=1
                        else:raise ValueError('unknown conditional direction')
                        try:iv=self.c.intervals(expr)
                        except ValueError:
                            # Unknown condition cannot grant access. Known restriction is applied conservatively.
                            if typ=='direction' and not eff:unknown.append(0)
                            elif typ=='access' and eff in (0,2):unknown.append(eff)
                            elif reopen is not None:reopen.add(bit)
                            continue
                        arr.append((eff,iv))
                rank={0:0,2:1,1:2};pts={self.c.start,self.c.end}
                for _,iv in aa+dd:
                    for x,y in iv:pts.update((x,y))
                spans=collections.defaultdict(list);ps=sorted(pts)
                for x,y in zip(ps,ps[1:]):
                    aa_now=[v for v,iv in aa if any(s<=x<e for s,e in iv)];dd_now=[v for v,iv in dd if any(s<=x<e for s,e in iv)]
                    av=min(aa_now,key=rank.get) if aa_now else base_a;dv=min(dd_now) if dd_now else base_d
                    effect=av if dv else 0
                    if lane=='DESTINATION' and effect:effect=2
                    # No grant from ambiguous base, physical limit or unrecognized access.
                    if any(x.endswith(':'+prof) for x in why):effect=0
                    if min([effect,*unknown],key=rank.get):potential|=bit
                    if effect!=base:spans[effect].append((x,y))
                for effect,iv in sorted(spans.items()):rules.append((bit,self.c.id(iv),effect))
                for effect in sorted(set(unknown)):rules.append((bit,self.c.id(unknown=True),effect))
            except ValueError as ex:
                why.append('CONDITIONAL_CONFLICT:'+prof+':'+str(ex));am&=~bit;dm&=~bit;potential&=~bit;rules=[r for r in rules if r[0]!=bit]
                # retain closed diagnostic edge; no unknown grant
        # Rules from unsupported profile are removed if uncertainty found for that profile.
        return am,dm,rules,potential,why
    def build_edges(self):
        counts=self._edge_storage.owner.counter() if self._edge_storage is not None and hasattr(self._edge_storage.owner,"counter") else collections.Counter();force=set(self.barriers)
        via_nodes={i for mem,_ in self.rels.values() for typ,i,role in mem if typ=='node' and role=='via'}
        for wid,(refs,t) in self.ways.items():
            if graph_class(t):counts.update(refs)
            if t.get('highway') or t.get('route')=='ferry':
                for n in set(refs)&via_nodes:self.source_incident[n].add(wid)
        for mem,t in self.rels.values():
            force.update(i for typ,i,r in mem if typ=='node' and r=='via')
            mw=[i for typ,i,r in mem if typ=='way' and r in ('from','via','to') and i in self.ways]
            for i,a in enumerate(mw):
                for b in mw[i+1:]:
                    if a!=b:force.update(set(self.ways[a][0])&set(self.ways[b][0]))
        for wid,(refs,t) in (self.ways.sorted_int_items() if hasattr(self.ways, "sorted_int_items") else sorted(self.ways.items())):
            cls=graph_class(t)
            if not cls:
                hw=t.get('highway');raws=[directional_value(t,p,d)[0] for _,p in PROFILES for d in ('forward','backward')]
                scoped_grant=any(k.split(':')[0] in ('motorcar','motorcycle','motor_vehicle','vehicle') and v in ALLOW|{'destination'} for k,v in t.items())
                conditional=any('conditional' in k and k.startswith(('motorcar','motorcycle','motor_vehicle','vehicle','access','oneway')) for k in t)
                candidate=bool((hw or t.get('route')=='ferry') and (t.get('route')=='ferry' or any(v in ALLOW|{'destination'} for k,v in t.items() if k.split(':')[0] in ('motorcar','motorcycle','motor_vehicle','vehicle','access')) or conditional))
                if candidate:
                    if mpf_class_closed(t):
                        self.record('way',wid,'RESOLVED_CLASS_CLOSED',tags=t,reason='MPF_01_02_CLASS_EXCLUSION')
                    elif hw in ('construction','proposed') or (hw=='steps' and not scoped_grant and not conditional) or (all(v in DENY for v in raws) and not conditional):
                        self.record('way',wid,'RESOLVED_CLASS_CLOSED',tags=t,reason='HARD_CLOSED_CLASS_OR_EXPLICIT_ALL_PROFILE_DENIAL')
                    else:self.record('way',wid,'BLOCK_CLASS_MAPPING',tags=t)
                continue
            if len(refs)<2 or any(n not in self.nodes for n in refs):self.record('way',wid,'BLOCK_MISSING_NODE_REF');continue
            cuts=[i for i,n in enumerate(refs) if i==0 or i==len(refs)-1 or counts[n]>1 or n in force]
            # Shared-node counting includes repeated nodes on a single way. Original indexes preserved.
            reopen={d:set() for d in ('forward','backward')}
            modes={d:self.way_access(wid,t,d,reopen[d]) for d in ('forward','backward')}
            why=sorted({x for m in modes.values() for x in m[4]})
            # RCC-02: pre-barrier source potential per direction/profile, recorded before any barrier cap.
            # Unresolved base access/direction keeps the bit possible even when pm=0 or a reason exists.
            pre={d:(m[3],sum(bit for bit,prof in PROFILES if bit_unresolved(m[4],prof)),sum(reopen[d])) for d,m in modes.items()}
            if why:self.sr_modes[wid]=modes # SR-07..10 input only; no effect on compilation
            # MPF-04 explicitly requires denial for an unknown static physical
            # maximum. Keep the closure conservative, including relation logic.
            # Final binary gate MUST prove every affected profile/direction and
            # no loss of prior accessible intervals; otherwise add a blocker.
            physical_closed=[]
            if why and all(x.startswith('UNMODELED_PHYSICAL_LIMIT:') for x in why):
                for d,m in modes.items():
                    for bit,prof in PROFILES:
                        if 'UNMODELED_PHYSICAL_LIMIT:'+prof not in m[4]:continue
                        proof=mpf04_unknown_static_bound(t,prof,d)
                        if proof and not (m[0]&bit or m[3]&bit or any(b&bit and eff in (1,2) for b,cid,eff in m[2])):
                            physical_closed.append({'direction':d,'profile':prof,'unknown_static_limits':proof})
                expected=sum('UNMODELED_PHYSICAL_LIMIT:'+prof in m[4] for d,m in modes.items() for bit,prof in PROFILES)
                if len(physical_closed)!=expected:physical_closed=[]
            if physical_closed:
                self.record('way',wid,'RESOLVED_MPF04_PHYSICAL_CLOSED',tags=t,proofs=physical_closed,requires_binary_and_access_regression=True)
                # Preserve the relation compiler's conservative unresolved-way treatment.
                self.blocked_ways.add(wid)
            elif why:self.record('way',wid,'BLOCK_ACCESS_POLICY',reasons=why,tags=t)
            elif mpf_mapping_candidate(t):self.record('way',wid,'RESOLVED_MPF_CLASS_PROJECTION',tags=t,road_class=cls,source_refs=refs,profiles={d:{'access_mask':m[0],'destination_mask':m[1],'potential_mask':m[3]} for d,m in modes.items()})
            elif any(static_denial(t,p,d) and (physical(t,p,d)[0]=='UNKNOWN' or lane_access(t,p,d)[0]=='UNKNOWN') for _,p in PROFILES for d in ('forward','backward')):
                self.record('way',wid,'RESOLVED_DOMINATING_DENIAL',tags=t,profiles=[{'profile':p,'direction':d,'denial':static_denial(t,p,d),'physical':physical(t,p,d)[0],'lane':lane_access(t,p,d)[0],'access_mask':modes[d][0],'destination_mask':modes[d][1]} for _,p in PROFILES for d in ('forward','backward')])
            elif any('lanes' in k.split(':') and k.split(':')[0] in ('access','vehicle','motor_vehicle','motorcar','motorcycle','oneway') for k in t):self.record('way',wid,'RESOLVED_LANE_PROJECTION',tags=t,profiles=[{'profile':p,'direction':d,'decision':lane_access(t,p,d)[0],'evidence':lane_access(t,p,d)[1]} for _,p in PROFILES for d in ('forward','backward')])
            elif any(k.split(':')[0] in LIMITS for k in t):self.record('way',wid,'RESOLVED_PHYSICAL_POLICY',tags=t,profiles=[{'profile':p,'direction':d,'state':physical(t,p,d)[0],'limits':physical(t,p,d)[1]} for _,p in PROFILES for d in ('forward','backward')])
            elif any(directional_value(t,p,d)[0]=='discouraged' for _,p in PROFILES for d in ('forward','backward')):
                self.record('way',wid,'RESOLVED_EXPLICIT_ACCESS_POLICY',tags=t,source_refs=refs,profiles={d:{'access_mask':m[0],'destination_mask':m[1],'potential_mask':m[3]} for d,m in modes.items()})
            for i,j in zip(cuts,cuts[1:]):
                shape=[self.nodes[n] for n in refs[i:j+1]];length=sum(distance(a,b) for a,b in zip(shape,shape[1:]));s=surface(t);fl=0
                for tag,flag in (('toll',1),('tunnel',2),('bridge',16)):
                    if t.get(tag) not in (None,'no','false','0'):fl|=flag
                if t.get('junction') in ('roundabout','circular'):fl|=4
                if t.get('route')=='ferry':fl|=64
                for a,b,d in [(i,j,'forward'),(j,i,'backward')]:
                    am,dm,rr,pm,_=modes[d];rr=list(rr);flags=fl|(8 if a>b else 0)
                    pm0,ub,rb=pre[d];possible=pm0|ub|rb;bev=[]
                    # Barrier at a boundary is intentionally conservative: close this incident segment
                    # unless the profile has explicit permission and there is no conditional/physical ambiguity.
                    bst={}
                    for n in sorted({refs[a],refs[b]}&self.barriers.keys()):
                        bt=self.barriers[n];flags|=128 if 'barrier' in bt and bt['barrier'] not in NOT_AN_OBSTACLE else 0
                        for bit,prof in PROFILES:
                            state,reason,receipt=barrier_mode(bt,prof,d)
                            bev.append((n,bit,state,reason))
                            prev=bst.get(bit,'PASS');bst[bit]=state if prev=='PASS' or (prev=='DESTINATION' and state!='PASS') else prev
                            # RCC-02: every incident barrier endpoint is evaluated independently against the
                            # pre-barrier possible access (not against a mask already reduced by another barrier).
                            if possible&bit:
                                k=(n,prof,d,state,reason)
                                row=self.barrier_receipts.setdefault(k,{'ways':set(),'tags':bt,'limits':receipt})
                                row['ways'].add(wid)
                            if state=='DESTINATION':
                                # All possible overrides must be capped; do not allow THROUGH at this node.
                                dm|=am&bit;rr=[(b,c,2 if b==bit and e==1 else e) for b,c,e in rr]
                            elif state!='PASS':
                                am&=~bit;dm&=~bit;pm&=~bit;rr=[x for x in rr if x[0]!=bit]
                    label=f'{wid}:{a}:{b}'
                    if why:self.sr_barrier[label]=bst
                    e={'label':label,'way':wid,'i0':a,'i1':b,'from':refs[a],'to':refs[b],'shape_e6':shape if a<b else list(reversed(shape)),'length_m':max(1,round(length)),'speed_kmh':min(10,speed(t,cls,s,d)) if mpf_mapping_candidate(t) else speed(t,cls,s,d),'road_class':cls,'flags':flags,'surface':s,'priority':max(1,round((.25 if mpf_mapping_candidate(t) else .6 if cls in (7,10) else 1)*(.1 if t.get('tracktype') in ('grade3','grade4','grade5') else 1)*100)),'curvature':round(250*min(1,distance(shape[0],shape[-1])/length)) if length else 0,'access_mask':am,'destination_mask':dm,'name':t.get('name','')}
                    if self._edge_storage is None:
                        self.edges.append(e);self.byway[wid].append(e);self.byout[e['from']].append(e);self.byin[e['to']].append(e);self.potential[label]=pm
                        self.edge_source[label]=(pm0,ub,rb,tuple(bev))
                    else:
                        self._edge_storage.add(e,pm,(pm0,ub,rb,tuple(bev)))
                    if (bev or ub or rb) and self._edge_storage is None:
                        self.barrier_evidence.append({'edge':label,'direction':d,'pre_barrier':{p:{'potential':bool(pm0&bit),'unresolved':bool(ub&bit),'unknown_reopening':bool(rb&bit),'rules':sorted([c,f] for x,c,f in modes[d][2] if x==bit)} for bit,p in PROFILES},
                                                      'barriers':[{'node':x,'profile':next(p for bb,p in PROFILES if bb==b),'state':s_,'reason':r_} for x,b,s_,r_ in bev],
                                                      'effective':{'access_mask':am,'destination_mask':dm,'potential_mask':pm}})
                    for bit,cid,eff in rr:
                        self.access.append({'edge':label,'condition':cid,'mask':bit,'effect':eff})
                        if eff in (1,2):self.opening_grants.add((label,bit))
        for (n,prof,d,state,reason),row in sorted(self.barrier_receipts.items()):
            # UNKNOWN remains a closed edge, not a grant. Binary validator independently proves all affected masks.
            if state=='UNKNOWN':self.blocked_nodes.add(n)
            self.record('node',n,'RESOLVED_BARRIER_CLOSED_CONSERVATIVE' if state=='UNKNOWN' else 'RESOLVED_BARRIER_POLICY',profile=prof,direction=d,decision=state,reason=reason,ways=sorted(row['ways']),tags=row['tags'],limits=row['limits'])
        if self._edge_storage is not None:self.barrier_receipts.clear()
        if not self.edges:raise ValueError('empty graph')
    def relation_profile(self,t,prof):
        typ=t.get('type','restriction');type_scope=typ.split(':',1)[1] if ':' in typ else None
        if type_scope and type_scope not in (prof,'vehicle','motor_vehicle'):
            if type_scope in UNRELATED or type_scope in ('motorcar','motorcycle'):return []
            raise ValueError('unknown restriction type scope '+type_scope)
        value,key=profile_value(t,prof)
        scopes={k.split(':')[1] for k in t if k.startswith('restriction:') and k.split(':')[1]!='conditional'}
        if scopes-UNRELATED-{'motorcar','motorcycle','vehicle','motor_vehicle'}:raise ValueError('unknown restriction tag scope')
        if value is None and not any(k.startswith('restriction:') for k in t):raise ValueError('missing restriction value')
        ex={x.strip() for x in t.get('except','').split(';') if x.strip()}
        if ex-UNRELATED-{'motorcar','motorcycle','vehicle','motor_vehicle'}:raise ValueError('unknown exception scope')
        if ex&{prof,'vehicle','motor_vehicle'}:
            if key and key!='restriction' and key.split(':')[-1] in (prof,'motor_vehicle','vehicle'):raise ValueError('exception conflicts with override')
            return []
        ks=['restriction:'+prof,'restriction:motor_vehicle','restriction:vehicle','restriction']
        raw=conditional_for(t,ks,key);base=[(self.c.start,self.c.end)];out=[];known=[];unknown=[]
        if raw:
            for v,expr in split_clauses(raw):
                if v not in RESTR|{'none'}:raise ValueError('unsupported conditional restriction '+v)
                try:iv=self.c.intervals(expr)
                except ValueError:
                    if v!='none':unknown.append(v)
                    # unknown opening exception never removes base rule
                    continue
                if any(max(a,x)<min(b,y) for a,b in iv for vv,jv in known if vv!=v for x,y in jv):raise ValueError('conflicting conditional maneuver')
                known.append((v,iv))
        for v,iv in known:
            base=subtract(base,iv)
        if value is not None and value!='none':
            if value not in RESTR:raise ValueError('unsupported restriction '+value)
            if base:out.append((value,0 if base==[(self.c.start,self.c.end)] else self.c.id(base)))
        for v,iv in known:
            if v!='none' and iv:out.append((v,self.c.id(iv)))
        # Unknown restrictive condition is always active. If it conflicts with another ONLY, block rather than guess.
        if unknown:
            if len(set(unknown+([value] if value else [])+[v for v,_ in known if v!='none']))>1:raise ValueError('unknown conditional maneuver conflicts')
            out.extend((v,self.c.id(unknown=True)) for v in sorted(set(unknown)))
        return sorted(set(out))
    def source_state(self,e,bit):
        """RCC-01: three-valued source state of one directed edge for one profile, derived from the pinned
        source under the current policy, never from the emitted candidate mask:
        ('CLOSED', proof) only for a complete applicable deny/direction/physical/lane/class proof over the whole
        coverage with no possible (unknown-condition) reopening, or a proven-closed barrier at an endpoint;
        ('ACCESS', mode) for THROUGH or DESTINATION source access (all other constraints still apply);
        ('UNRESOLVED', reason) otherwise. An SR candidate bit (tentative SR-07..10 narrowing, accepted only with its
        SR-12 proof and the relation's dependency) is ACCESS when the candidate grants it, else UNRESOLVED."""
        lab=e['label']
        if (lab,bit) in self.sr_candidate_bits:
            return ('ACCESS','SR_CANDIDATE') if self.potential[lab]&bit else ('UNRESOLVED','SR_CANDIDATE_CLOSURE_UNPROVEN')
        pm0,ub,rb,bev=self.edge_source[lab]
        if ub&bit:return ('UNRESOLVED','WAY_SOURCE_ACCESS_UNRESOLVED')
        closed=sorted(n for n,b,st,r in bev if b==bit and st=='CLOSED')
        if closed:return ('CLOSED','BARRIER_CLOSED:'+str(closed[0]))
        if not pm0&bit:
            if rb&bit:return ('UNRESOLVED','UNKNOWN_CONDITION_MAY_REOPEN')
            return ('CLOSED','WAY_SOURCE_CLOSED')
        if any(b==bit and st=='UNKNOWN' for n,b,st,r in bev):return ('UNRESOLVED','BARRIER_UNKNOWN')
        return ('ACCESS','THROUGH_OR_DESTINATION')
    def paths(self,mem,value,bit):
        fr=[i for typ,i,r in mem if typ=='way' and r=='from'];to=[i for typ,i,r in mem if typ=='way' and r=='to'];via=[(typ,i) for typ,i,r in mem if r=='via']
        if any(r not in ('from','to','via','location_hint') or (r in ('from','to') and typ!='way') for typ,i,r in mem):raise ValueError('unexpected member role')
        if not fr or not to or not via or (len(fr)>1 and value!='no_entry') or (len(to)>1 and value!='no_exit'):raise ValueError('member cardinality')
        if any(w not in self.ways for w in fr+to+[i for typ,i in via if typ=='way']):raise ValueError('missing source way')
        if any(n not in self.nodes for typ,n in via if typ=='node'):raise ValueError('missing via node')
        related=set(fr+to+[i for typ,i in via if typ=='way'])
        unresolved_way=bool(related&self.blocked_ways)
        unresolved_node=any(n in self.blocked_nodes for typ,n in via if typ=='node')
        # RCC-01: every inactivity (NO approach/exit, ONLY trigger/exit, via-way sequence) relies on a source
        # proof per directed edge (source_state), never on an emitted mask, a missing grant or blocked-node membership.
        state=lambda e:self.source_state(e,bit)
        def live(es,what):
            unres=[e['label']+':'+state(e)[1] for e in es if state(e)[0]=='UNRESOLVED']
            if unres:raise ValueError('unresolved '+what+' source access (no proven closure): '+','.join(sorted(unres)[:4]))
            return [e for e in es if state(e)[0]=='ACCESS']
        # Resolve geometry independently of traversal availability; then retain only feasible incoming directions.
        allseq=[];dead=[];inactive=[]
        if len(via)==1 and via[0][0]=='node':
            n=via[0][1]
            for w in fr+to:
                if n not in self.ways[w][0]:raise ValueError('via not incident on source way')
                if self.ways[w][0].count(n)>1:raise ValueError('repeated via incidence ambiguous')
                if graph_class(self.ways[w][1]) is not None and not any(e['from']==n or e['to']==n for e in self.byway[w]):raise ValueError('supported way absent at via')
                if graph_class(self.ways[w][1]) is None:
                    wt=self.ways[w][1];prof=next(p for b,p in PROFILES if b==bit);raw,_=directional_value(wt,prof,'forward');raw2,_=directional_value(wt,prof,'backward')
                    if wt.get('highway') not in ('construction','proposed','footway','cycleway','pedestrian','path','steps','bridleway','corridor','platform','raceway','escape') and not (raw in DENY and raw2 in DENY):raise ValueError('unsupported member class not proven closed')
            if any(w in self.blocked_ways and not self.byway[w] for w in fr):raise ValueError('unresolved approach has no emitted geometry')
            candidates=[e for w in fr for e in self.byway[w] if e['to']==n]
            incoming=live(candidates,'relation approach')
            outgoing=[e for w in to for e in self.byway[w] if e['from']==n]
            if not incoming:
                # Every approach candidate is source-proven closed (or the approach way is a source-excluded class).
                return [],[],['NO_FEASIBLE_APPROACH_FINAL_CLOSURE' if unresolved_way or unresolved_node else 'NO_FEASIBLE_APPROACH']
            if unresolved_way:raise ValueError('related way has unresolved access or geometry')
            if unresolved_node:raise ValueError('via has unresolved barrier access')
            for w in fr:
                inc=[e for e in incoming if e['way']==w]
                if len(inc)>1:raise ValueError('ambiguous incoming direction')
            for e in incoming:
                opts=outgoing
                if e['way'] in to and value.endswith('u_turn'):
                    if any(w!=e['way'] for w in to):raise ValueError('mixed same-way U-turn')
                    opts=[x for x in outgoing if x['way']==e['way'] and x['i0']==e['i1'] and x['i1']==e['i0']]
                    feasible=live(opts,'relation exit')
                elif e['way'] in to:raise ValueError('same-way non-U-turn ambiguous')
                else:
                    # Exclude directionally closed reverse edge when a unique feasible target exists.
                    feasible=live(outgoing,'relation exit')
                    if feasible:opts=feasible
                    elif len(outgoing)>1 and len(to)==1:opts=[] # all source-proven closed, ONLY_DEAD below
                if len(opts)>1 and value!='no_exit':raise ValueError('ambiguous outgoing direction')
                if not feasible or not opts:
                    if value.startswith('only_'):dead.append([e['label']])
                    else:inactive.append('NO_FEASIBLE_EXIT')
                else:allseq.extend([e['label'],x['label']] for x in opts if x in feasible)
        elif all(typ=='way' for typ,_ in via):
            if unresolved_way:raise ValueError('related way has unresolved access or geometry')
            vs=[i for _,i in via];chain=[*fr,*vs,*to]
            if len(set(chain))!=len(chain):raise ValueError('repeated via-way chain')
            for f in fr:
                for t in to:
                    ways=[f,*vs,t];joins=[]
                    for a,b in zip(ways,ways[1:]):
                        common=set(self.ways[a][0])&set(self.ways[b][0])
                        if len(common)!=1:raise ValueError('ambiguous/missing via-way junction')
                        n=next(iter(common));
                        if self.ways[a][0].count(n)!=1 or self.ways[b][0].count(n)!=1:raise ValueError('repeated via-way junction')
                        joins.append(n)
                    ins=live([e for e in self.byway[f] if e['to']==joins[0]],'via-way approach')
                    if not ins:inactive.append('NO_FEASIBLE_APPROACH');continue
                    if len(ins)!=1:raise ValueError('ambiguous via-way incoming')
                    prefix=[ins[0]]
                    for idx,w in enumerate(vs):
                        refs=self.ways[w][0];a=refs.index(joins[idx]);b=refs.index(joins[idx+1]);sgn=1 if b>a else -1
                        if a==b:raise ValueError('zero-length via way')
                        byidx={e['i0']:e for e in self.byway[w] if (e['i1']-e['i0'])*sgn>0}
                        while a!=b:
                            e=byidx.get(a)
                            if not e or (e['i1']-b)*sgn>0:raise ValueError('missing via-way segment')
                            prefix.append(e);a=e['i1']
                    # The first source-proven closed segment ends the sequence; an unresolved segment before it blocks.
                    first_closed=len(prefix)
                    for i,e in enumerate(prefix):
                        st=state(e)[0]
                        if st=='UNRESOLVED':raise ValueError('unresolved via-way sequence source access (no proven closure): '+e['label'])
                        if st=='CLOSED':first_closed=i;break
                    exits=live([e for e in self.byway[t] if e['from']==joins[-1]],'via-way exit') if first_closed==len(prefix) else []
                    if len(exits)>1:raise ValueError('ambiguous via-way exit')
                    if first_closed<len(prefix) or not exits:
                        if value.startswith('only_'):dead.append([e['label'] for e in prefix[:first_closed]])
                        else:inactive.append('NO_FEASIBLE_SEQUENCE')
                    else:allseq.append([e['label'] for e in prefix+exits])
        else:raise ValueError('unsupported mixed via members')
        if allseq and dead:raise ValueError('mixed ONLY_DEAD and live alternatives')
        return sorted(set(map(tuple,allseq))),sorted(set(map(tuple,dead))),inactive
    def mpf_inactive_proof(self,mem,value,bit):
        """MPF-03: prove a malformed restriction cannot affect any reachable
        transition, without altering access. Only exact known roles; no invented
        member or location, no claim of legal survey. Unknown source is a blocker.
        An ONLY is never dismissed merely because its specified exit is closed.
        """
        if any(role not in ('from','to','via','location_hint') or (role in ('from','to') and typ!='way') or (role=='via' and typ not in ('node','way')) for typ,n,role in mem):return None
        if any((typ=='way' and n not in self.ways) or (typ=='node' and n not in self.nodes) or typ not in ('way','node') for typ,n,role in mem):return None
        if not value in RESTR:return None
        prof=next(p for b,p in PROFILES if b==bit)
        def closed(e):
            if e['access_mask']&bit or self.potential[e['label']]&bit or (e['label'],bit) in self.opening_grants:return False
            # Absence of a grant is not evidence that an uncertain ordinary road
            # is legally closed. Require an independent, supported reason.
            _,t=self.ways[e['way']];d='forward' if e['i1']>e['i0'] else 'backward'
            if static_denial(t,prof,d) or physical(t,prof,d)[0]=='CLOSED' or lane_access(t,prof,d)[0]=='CLOSED':return True
            if t.get('highway') in MPF_NONMOTOR:
                evidence=next(x for x in policy(t,mpf=True)['evidence'] if x['profile']==prof and x['direction']==d)
                if evidence['reason'] in ('MPF_NONMOTOR_DEFAULT_DENY','CLASS_DEFAULT_DENY') and not any('conditional' in k.split(':') for k in t):return True
            for n in (e['from'],e['to']):
                if n in self.barriers and barrier_mode(self.barriers[n],prof,d)[0]=='CLOSED':return True
            return False
        def known_closed_way(w):
            if w in self.blocked_ways:return False
            refs,t=self.ways[w];es=self.byway.get(w,[])
            if any(n in self.blocked_nodes for n in refs):return False
            return (bool(es) and all(closed(e) for e in es)) or (not es and mpf_class_closed(t))
        # A complete, exact NO chain through a hard-excluded source way cannot
        # exist in the graph. The original source identity is preserved. No
        # inference about a missing member or an ONLY obligation is allowed.
        if value.startswith('no_'):
            chain=exact_no_via_chain(mem,self.ways)
            if chain is not None:
                ids,joins=chain
                excluded=[w for w in ids[1:-1] if self.ways[w][1].get('highway') in MPF_HARD_CLOSED and graph_class(self.ways[w][1]) is None and not self.byway.get(w) and w not in self.blocked_ways and mpf_class_closed(self.ways[w][1])]
                if excluded:
                    return {'kind':'EXACT_NO_HARD_CLOSED_VIA','role':'via','ways':ids,'joins':joins,'excluded_ways':excluded,'source_ways':{str(w):{'refs':self.ways[w][0],'tags':self.ways[w][1]} for w in ids},'edge_labels':[],'changed_edges':0}
        # A known source approach that cannot be traversed anywhere is sufficient,
        # even if its via or target is missing. Require every stated approach.
        for role in ('from','to') if value.startswith('no_') else ('from',):
            ids=sorted({n for typ,n,r in mem if typ=='way' and r==role})
            if ids and all(known_closed_way(w) for w in ids):
                es=[e for w in ids for e in self.byway.get(w,[])]
                return {'kind':'WHOLE_SOURCE_ROLE_CLOSED','role':role,'ways':ids,'source_ways':{str(w):{'refs':self.ways[w][0],'tags':self.ways[w][1]} for w in ids},'edge_labels':sorted(e['label'] for e in es),'changed_edges':0}
        # Missing from/to roles must be treated as ALL incident candidates; never
        # infer which road was intended. Require an exact, single via and no
        # inconsistent known incidence. Excluded/unknown nonmotor ways are checked.
        via=[(typ,n) for typ,n,r in mem if r=='via']
        if len(via)!=1 or via[0][0]!='node':return None
        n=via[0][1]
        if n in self.blocked_nodes:return None
        if any(n not in self.ways[w][0] for typ,w,r in mem if typ=='way' and r in ('from','to')):return None
        # Exact node incidence: a known from-role constrains the possible
        # approach. For NO, a known to-role constrains the possible exit.
        # If a role is missing, enumerate ALL source ways incident at via.
        # No new closures; independently prove every relevant directed edge.
        all_ws=sorted(self.source_incident[n])
        if not all_ws:return None
        sides=[('incoming','from',self.byin.get(n,[]))]
        if value.startswith('no_') and any(typ=='way' and role=='to' for typ,_,role in mem):sides.append(('outgoing','to',self.byout.get(n,[])))
        for side,role,all_es in sides:
            known=sorted({w for typ,w,r in mem if typ=='way' and r==role})
            ws=known or all_ws
            if not set(ws)<=set(all_ws):continue
            valid=True
            for w in ws:
                if w in self.blocked_ways:valid=False;break
                es=self.byway.get(w,[])
                if not es:
                    if not mpf_class_closed(self.ways[w][1]):valid=False;break
                elif not any(e['from']==n or e['to']==n for e in es):valid=False;break
            if not valid:continue
            es=[e for e in all_es if e['way'] in ws]
            if all(closed(e) for e in es):
                return {'kind':('VIA_SOURCE_ROLE_CLOSED' if known else 'ALL_VIA_'+side.upper()+'_CLOSED'),'side':side,'role':role,'via':n,'ways':ws,'source_ways':{str(w):{'refs':self.ways[w][0],'tags':self.ways[w][1]} for w in ws},'edge_labels':sorted(e['label'] for e in es),'changed_edges':0}
        return None
    def build_relations(self):
        for rid,(mem,t) in (self.rels.sorted_int_items() if hasattr(self.rels,"sorted_int_items") else sorted(self.rels.items())):
            groups=[];statuses=[];fail=[]
            normalized=redundant_unroled_no_members(mem,t,self.ways)
            effective=normalized if normalized is not None else mem
            for bit,prof in PROFILES:
                try:
                    rules=self.relation_profile(t,prof)
                    if not rules:statuses.append({'profile':prof,'status':'NOT_APPLICABLE'});continue
                    for value,cid in rules:
                        try:seq,dead,inactive=self.paths(effective,value,bit)
                        except (ValueError,KeyError) as err:
                            proof=self.mpf_inactive_proof(mem,value,bit) if normalized is None else None
                            if proof is None:raise
                            statuses.append({'profile':prof,'value':value,'condition':cid,'status':'MPF03_INACTIVE_PROVED','patterns':[],'reason':[str(err)],'mpf03_proof':proof});continue
                        # Group alternatives from a single relation, per profile+condition. No dropping unresolved rules.
                        if seq:groups.append({'relation':rid,'kind':2 if value.startswith('only_') else 1,'condition':cid,'mask':bit,'patterns':seq})
                        if dead:groups.append({'relation':rid,'kind':3,'condition':cid,'mask':bit,'patterns':dead})
                        statuses.append({'profile':prof,'value':value,'condition':cid,'status':'COMPILED_ONLY_DEAD' if dead else 'COMPILED' if seq else 'INACTIVE_BY_VERIFIED_GRAPH_POLICY','patterns':seq or dead,'reason':inactive})
                except (ValueError,KeyError) as e:fail.append({'profile':prof,'reason':str(e)})
            self.groups.extend(groups)
            row=self.record('relation',rid,'BLOCK_SOURCE_RELATION' if fail else 'COMPILED_OR_POLICY_INACTIVE',profiles=statuses,errors=fail,tags=t,members=mem,source_ways={str(w):{'tags':self.ways[w][1],'refs':self.ways[w][0]} for typ,w,role in mem if typ=='way' and w in self.ways})
            if normalized is not None:row['mpf03_normalization']={'kind':'EXACT_REDUNDANT_UNROLED_NO_COPIES','effective_members':normalized,'original_members_retained':True}
            self.relation_results[rid]=row
    def shortcuts(self):
        # Bounded deterministic candidates. Access/profile intersection is necessary,
        # not sufficient: consumer must replay all edges and incoming maneuver state.
        result=[];seen=set();classes={1,2,3,4,5,6,11,12,13,14,15}
        eligible=lambda e:bool(e['access_mask'] & ~e['destination_mask']) and e['road_class'] in classes
        mask=lambda e:e['access_mask'] & ~e['destination_mask']
        cell=lambda n:tuple(x//100000 for x in self.nodes[n])
        def add(path):
            seq=tuple(v['label'] for v in path)
            if seq not in seen:seen.add(seq);result.append(seq)
        seeds=[e for e in self.edges if eligible(e) and cell(e['from'])!=cell(e['to'])]
        # Extra start points at major junctions, deterministic bounded budget.
        extra=[e for e in self.edges if eligible(e) and cell(e['from'])==cell(e['to']) and len({x['to'] for x in self.byout[e['from']] if eligible(x)})>=3]
        seeds+=extra[:12000]
        for e in seeds:
            first=sorted((x for x in self.byout[e['to']] if eligible(x) and mask(x)&mask(e) and x['to']!=e['from']),key=lambda x:x['label'])[:3]
            for x in first:
                path=[e,x];visited={e['from'],e['to'],x['to']};m=mask(e)&mask(x)
                while len(path)<16:
                    choices=[v for v in self.byout[path[-1]['to']] if v['to'] not in visited and eligible(v) and mask(v)&m]
                    if len(choices)!=1:break
                    v=choices[0];path.append(v);visited.add(v['to']);m&=mask(v)
                    if len(path) in (4,8):add(path)
                add(path)
        return result
    def compile(self,source):
        self.build_edges();self.build_relations();ids={e['from'] for e in self.edges}|{e['to'] for e in self.edges}
        return {'nodes':[{'id':i,'coord_e6':self.nodes[i]} for i in sorted(ids)],'edges':self.edges,'groups':self.groups,'conditions':self.c.rows,'access_rules':self.access,'shortcuts':self.shortcuts(),'source':source,'condition_coverage_utc':[self.c.start,self.c.end]}

def write_json(path,x):Path(path).write_text(json.dumps(x,ensure_ascii=False,sort_keys=True,indent=2)+'\n')
def run(xml,out,source,start,end,tz,dispositions=None,require_zero_blockers=False,source_resolution=False,sr_limits=None,ledger_only=False,tzif_sha256=None, *, storage=None, warn_policy=None):
    out=Path(out);out.mkdir(parents=True,exist_ok=False);versions=(storage.mapping() if storage else {}) if source_resolution else None;nodes,ways,rels,barriers=read_xml(xml,versions,storage=storage);print(f'OSM graph2 input: {len(nodes)} nodes {len(ways)} ways {len(rels)} restrictions',flush=True)
    missing=[]
    for rid,(members,t) in (rels.sorted_int_items() if hasattr(rels,"sorted_int_items") else sorted(rels.items())):
        for typ,i,role in members:
            if typ=='way' and i not in ways or typ=='node' and i not in nodes or typ=='relation' and i not in rels:
                missing.append({'relation_id':rid,'type':typ,'id':i,'role':role})
    write_json(out/'source-closure.json',{'missing_members':missing,'unique_missing':len({(r['type'],r['id']) for r in missing}),'status':('WARN_SOURCE_REFERENCES_IGNORED' if warn_policy else 'BLOCK_SOURCE_REFERENCES') if missing else 'PASS','recovery':'same pinned parent only; never from later snapshot'})
    c=Compiler(nodes,ways,rels,barriers,Conditions(start,end,tz),edge_storage=storage.compiler_edges() if storage else None);c.build_edges();c.build_relations()
    sr_report=None
    if source_resolution:
        # SR-01..SR-12: narrowing only, keyed by version/PBF/context; rejected clusters stay blockers.
        import source_resolution as SR
        sr_report=SR.resolve(c,versions,source.get('pbf_sha256'),sr_limits,context_ids={'tzif_sha256':tzif_sha256} if tzif_sha256 else None)
        write_json(out/'source-resolution.json',sr_report)
        # MAP-SR-004: full regional IR for the independent IR evaluator (runs before any binary build).
        from storage import ir_json
        ir_json(out/'ir-graph.json.gz',{'schema':'apex-sr-ir/1','source':source,'coverage':[c.c.start,c.c.end],'tz':getattr(c.c.tz,'key',None),'access_rules':c.access,'conditions':c.c.rows,'groups':c.groups}, {'edges':({k:e[k] for k in ('label','way','i0','i1','from','to','length_m','access_mask','destination_mask')} for e in c.edges)})
        write_ir_full(out,source,c)
        print(f'Source resolution: {json.dumps(sr_report["counts"],sort_keys=True)}',flush=True)
    # Match the 464 receipts before emission, so missing original identities cannot be ignored.
    checked=[]
    if dispositions:
        rows=list(csv.DictReader(open(dispositions,encoding='utf-8-sig')));assert len(rows)==464 and len({r['case_id'] for r in rows})==464
        for row in rows:
            rid=int(row['osm_relation'].lstrip('r'));r=c.relation_results.get(rid);n=int(row['via_osm_id']);f=int(row['from_way']);t=int(row['to_way'])
            coord=(round(float(row['lat'])*1e6),round(float(row['lon'])*1e6));same=r is not None and nodes.get(n)==coord and all(x in [tuple(m) for m in r['members']] for x in [('node',n,'via'),('way',f,'from'),('way',t,'to')])
            if not same:c.record('receipt',row['case_id'],'BLOCK_464_SOURCE_IDENTITY',relation=rid,expected_coord=coord,actual_coord=nodes.get(n))
            checked.append((row,r,n,f,t,same))
    if ledger_only:
        # Region resolution + full ledger only; never emits graph files (generation needs the preflight gate).
        WARN=(warn_policy or {}).get('map') or {}
        with (out/'source-ledger.jsonl').open('w') as f:
            for row in c.ledger:
                if row['status'] in WARN:row={**row,'status':WARN[row['status']],'original_status':row['status']}
                f.write(json.dumps(row,ensure_ascii=False,sort_keys=True)+'\n')
        if WARN:
            # Decyzja Adriana (14.12): błędne restrykcje i drogi, których nie umiemy ocenić, to ostrzeżenia, nie blokady wydania.
            # Drogi: krawędzie mają access_mask 0 (zamknięte dla tras) albo brak krawędzi (klasa nieznana); relacje pomijane.
            rem=[r for r in c.blockers if r['status'] not in WARN];wc=collections.Counter(r['status'] for r in c.blockers if r['status'] in WARN)
            gate={'status':'PASS' if not rem else 'NO_GO_PRE_GENERATION','source_resolution':sr_report['counts'] if sr_report else None,'compiler_blockers':len(rem),'blocker_breakdown':dict(collections.Counter(r['status'] for r in rem)),'source_missing_members':0,'source_missing_members_ignored':len(missing),'accepted_warnings':dict(wc),'warning_policy':{k:v for k,v in warn_policy.items() if k!='map'},'warning_status_map':WARN,'map_generated':False,'ledger_rows':len(c.ledger),'edges':len(c.edges),'groups':len(c.groups),'access_rules':len(c.access),'relations':len(c.rels),'ways':len(c.ways),'nodes':len(c.nodes)}
            write_json(out/'pre-generation-gate.json',gate)
            if source_resolution:write_ir_manifest(out,source,c,tzif_sha256,'LEDGER_ONLY_IR')
            return gate
        gate={'status':'PASS' if not (c.blockers or missing) else 'NO_GO_PRE_GENERATION','source_resolution':sr_report['counts'] if sr_report else None,'compiler_blockers':len(c.blockers),'blocker_breakdown':dict(collections.Counter(r['status'] for r in c.blockers)),'source_missing_members':len(missing),'map_generated':False,'ledger_rows':len(c.ledger),'edges':len(c.edges),'groups':len(c.groups),'access_rules':len(c.access),'relations':len(c.rels),'ways':len(c.ways),'nodes':len(c.nodes)}
        write_json(out/'pre-generation-gate.json',gate)
        if source_resolution:write_ir_manifest(out,source,c,tzif_sha256,'LEDGER_ONLY_IR')
        return gate
    if require_zero_blockers and (c.blockers or missing):
        with (out/'source-ledger.jsonl').open('w') as f:
            for row in c.ledger:f.write(json.dumps(row,ensure_ascii=False,sort_keys=True)+'\n')
        write_json(out/'pre-generation-gate.json',{'status':'NO_GO_PRE_GENERATION','source_resolution':sr_report['counts'] if sr_report else None,'compiler_blockers':len(c.blockers),'blocker_breakdown':dict(collections.Counter(r['status'] for r in c.blockers)),'source_missing_members':len(missing),'map_generated':False,'publication_authorized':False,'integration_authorized':False})
        raise ValueError('NO_GO_PRE_GENERATION: source/compiler blockers remain; no graph files emitted')
    ids={e['from'] for e in c.edges}|{e['to'] for e in c.edges}
    ir={'nodes':[{'id':i,'coord_e6':c.nodes[i]} for i in sorted(ids)],'edges':c.edges,'groups':c.groups,'conditions':c.c.rows,'access_rules':c.access,'shortcuts':c.shortcuts(),'source':source,'condition_coverage_utc':[c.c.start,c.c.end]}
    print(f'Graph2: {len(ir["nodes"])} nodes {len(ir["edges"])} edges {len(ir["groups"])} groups {len(ir["shortcuts"])} witnesses; {len(c.blockers)} blockers',flush=True)
    # Emitter validates binary structure via normative reference. Its manifest is fixture-shaped ONLY
    # for the validator adapter, not shipped as runtime capability evidence.
    synthetic={**ir,'source':{'kind':'synthetic','id':'internal-structural-adapter','time_zone':'Europe/Warsaw','tzdb_version':source['tzdb_version']}}
    m=emit(synthetic,out/'graph',validate=False);edge_ids=json.loads((out/'graph/edge-labels.json').read_text())
    # Write real directed edge witnesses into the ledger/464 cases.
    for r in c.relation_results.values():
        for p in r['profiles']:
            if 'patterns' in p:p['edge_id_patterns']=[[edge_ids[e] for e in seq] for seq in p['patterns']]
            if 'mpf03_proof' in p:p['mpf03_proof']['edge_ids']=sorted(edge_ids[e] for e in p['mpf03_proof']['edge_labels'])
    with (out/'source-ledger.jsonl').open('w') as f:
        for row in c.ledger:f.write(json.dumps(row,ensure_ascii=False,sort_keys=True)+'\n')
    verdict_counts=collections.Counter()
    if checked:
        with (out/'verdicts-464.csv').open('w',newline='',encoding='utf-8-sig') as f:
            fields=['case_id','osm_relation','previous_disposition','verdict','profiles','errors','incoming_edges','outgoing_edges','drop_rule_authorized','native_status'];wr=csv.DictWriter(f,fieldnames=fields);wr.writeheader()
            for row,r,n,fw,tw,same in checked:
                def side(w,incoming):
                    return [{'edge_id':edge_ids[e['label']],'label':e['label'],'from':e['from'],'to':e['to'],'access_mask':e['access_mask'],'destination_mask':e['destination_mask'],'potential_mask':c.potential[e['label']]} for e in c.byway[w] if (e['to'] if incoming else e['from'])==n]
                ps=r['profiles'] if r else []
                verdict='BLOCK_464_SOURCE_IDENTITY' if not same else 'BLOCK_SOURCE_RELATION' if r['errors'] else 'COMPILED_ONLY_DEAD' if any(p['status']=='COMPILED_ONLY_DEAD' for p in ps) else 'COMPILED_DIRECTED_RULE' if any(p['status']=='COMPILED' for p in ps) else 'INACTIVE_BY_GRAPH_POLICY'
                verdict_counts[verdict]+=1
                wr.writerow({'case_id':row['case_id'],'osm_relation':row['osm_relation'],'previous_disposition':row['r4_disposition'],'verdict':verdict,'profiles':json.dumps(ps),'errors':json.dumps(r['errors'] if r else ['relation absent']),'incoming_edges':json.dumps(side(fw,True)),'outgoing_edges':json.dumps(side(tw,False)),'drop_rule_authorized':'false','native_status':'NOT_RUN_D1'})
    result={'status':'EMITTED_PENDING_VALIDATION' if not c.blockers else 'BLOCK_SOURCE_EMITTED_PENDING_VALIDATION','nodes':len(ir['nodes']),'edges':len(ir['edges']),'groups':len(ir['groups']),'conditions':len(ir['conditions']),'access_rules':len(ir['access_rules']),'shortcuts':len(ir['shortcuts']),'blockers':len(c.blockers),'barrier_unique_nodes_blocked':len(c.blocked_nodes),'blocker_breakdown':dict(collections.Counter(r['status'] for r in c.blockers)),'source_missing_members':len(missing),'relation_status_counts':dict(collections.Counter(r['status'] for r in c.relation_results.values())),'verdict_464_counts':dict(verdict_counts),'graph_generation_id':m['graph_generation_id'],'source':source,'publication_authorized':False,'integration_authorized':False,'native_status':'NOT_RUN_D1','reproducibility_scope':'independent second process required by operator','source_resolution':sr_report['counts'] if sr_report else None}
    write_json(out/'summary.json',result)
    if source_resolution:write_ir_manifest(out,source,c,tzif_sha256,'IR_WITH_GRAPH')
    return result

IR_FULL_SCHEMA='apex-sr-ir-full/1';IR_MANIFEST_SCHEMA='apex-sr-ir-manifest/1'
def write_ir_full(out,source,c):
    # D-MPF-20261211-01 P3: diagnostic full IR sidecar (versioned, separate from ir-graph.json.gz whose fields,
    # order and meaning are unchanged). Every unchanged attribute of the actual Compiler.edges after source
    # resolution, 1:1 keyed by the directed occurrence (way,i0,i1,from,to; label way:i0:i1). No emit, no binary.
    from storage import ir_json
    ids=c.edges.graph_nodes() if hasattr(c.edges,'graph_nodes') else sorted({e['from'] for e in c.edges}|{e['to'] for e in c.edges})
    ir_json(out/'ir-full.json.gz',{'schema':IR_FULL_SCHEMA,'key':['way','i0','i1','from','to'],'source':source,'coverage':[c.c.start,c.c.end],'tz':getattr(c.c.tz,'key',None),'access_rules':c.access,'conditions':c.c.rows,'groups':c.groups}, {'edges':(dict(e) for e in c.edges),'nodes':({'id':i,'coord_e6':c.nodes[i]} for i in ids)})
def write_ir_manifest(out,source,c,tzif_sha256,mode):
    # IR manifest (never graph/manifest.json): hashes of every IR-stage file, policy, coverage and source identity.
    def fsha(p):
        h=hashlib.sha256()
        with open(p,'rb') as f:
            for b in iter(lambda:f.read(1<<20),b''):h.update(b)
        return h.hexdigest()
    gen=Path(__file__).resolve().parent;pm=hashlib.sha256()
    for name in ('access_policy.py','conditional.py','lane_policy.py','physical_policy.py'):pm.update(name.encode()+b'\0'+(gen/name).read_bytes()+b'\0')
    files={n:fsha(out/n) for n in ('ir-graph.json.gz','ir-full.json.gz','source-resolution.json','source-closure.json','source-ledger.jsonl','pre-generation-gate.json') if (out/n).is_file()}
    write_json(out/'ir-manifest.json',{'schema':IR_MANIFEST_SCHEMA,'mode':mode,'files':files,'source':source,
        'source_sha256':hashlib.sha256(json.dumps(source,sort_keys=True,separators=(',',':')).encode()).hexdigest(),
        'condition_coverage_utc':[c.c.start,c.c.end],'tz':getattr(c.c.tz,'key',None),'tzif_sha256':tzif_sha256,'policy_sha256':pm.hexdigest(),
        'edges':len(c.edges),'access_rules':len(c.access),'groups':len(c.groups),'conditions':len(c.c.rows),
        'graph_emitted':mode!='LEDGER_ONLY_IR','binary':'NOT_RUN' if mode=='LEDGER_ONLY_IR' else 'EMITTED_LOCAL_ONLY'})

if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--xml',required=True);a.add_argument('--out',required=True);a.add_argument('--source',required=True);a.add_argument('--start',type=int,required=True);a.add_argument('--end',type=int,required=True);a.add_argument('--tzif',required=True);a.add_argument('--dispositions');a.add_argument('--require-zero-blockers',action='store_true');a.add_argument('--source-resolution',action='store_true');a.add_argument('--sr-limits');a.add_argument('--ledger-only',action='store_true');v=a.parse_args()
    with open(v.tzif,'rb') as f:tz=ZoneInfo.from_file(f,key='Europe/Warsaw')
    run(v.xml,v.out,json.loads(Path(v.source).read_text()),v.start,v.end,tz,v.dispositions,v.require_zero_blockers,v.source_resolution,json.loads(v.sr_limits) if v.sr_limits else None,v.ledger_only,hashlib.sha256(Path(v.tzif).read_bytes()).hexdigest())
