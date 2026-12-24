#!/usr/bin/env python3
"""Match every incomplete NTG reference to exact OSM evidence. Read-only.
An identity match does not establish access, direction or legality. No rule is
removed. Uses osmium OPL twice, verifies the original PBF digest before/after.
"""
import argparse,collections,csv,json,subprocess
from pathlib import Path
from decimal import Decimal
from final_gate import digest
from source_policy import parse_opl,compile_shared,way_policy
MASK=0xffffffff

def oidnum(x,prefix):
    if not x.startswith(prefix) or not x[1:].isdigit():raise ValueError('invalid OSM id '+x)
    return int(x[1:])
def old_kind(tags):
    # Mirror historical build_map.restriction_of's kind selection, NOT legal policy.
    v=tags.get('restriction:motorcycle') or tags.get('restriction:motorcar') or tags.get('restriction') or ''
    if 'motorcar' in tags.get('except','') or 'motorcycle' in tags.get('except',''):return None
    return 1 if v.startswith('no_') else 2 if v.startswith('only_') else None

def fields(line):
    parts=line.strip().split(' ')
    return {p[0]:p[1:] for p in parts[1:] if p and p[0] in 'xyN'}
def way_nodes(line):
    return [oidnum(x,'n') for x in fields(line).get('N','').split(',') if x]
def coord(line):
    d=fields(line)
    return (round(Decimal(d['y'])*1000000),round(Decimal(d['x'])*1000000)) if d.get('x') and d.get('y') else None

def inputs(rows):
    targets=collections.defaultdict(list);ways=set()
    for i,r in enumerate(rows):
        a,b,k=int(r['from_way_u32']),int(r['to_way_u32']),int(r['kind']);
        if not(0<=a<=MASK and 0<=b<=MASK and k in (1,2)):raise ValueError('invalid NTG reference')
        targets[a,b,k].append(i);ways.update((a,b))
    return targets,ways

def collect(rows,lines):
    targets,lowids=inputs(rows);matches=collections.defaultdict(list);ways=collections.defaultdict(dict);viaids=set()
    for line in lines:
        oid=line.split(' ',1)[0]
        if oid.startswith('w'):
            wid=oidnum(oid,'w');low=wid&MASK
            if low not in lowids:continue
            _,tags,_=parse_opl(line)
            if wid in ways[low]:raise ValueError('duplicate full OSM way id')
            ways[low][wid]={'id':wid,'tags':tags,'nodes':way_nodes(line)}
        elif oid.startswith('r'):
            oid,t,m=parse_opl(line)
            if t.get('type')!='restriction':continue
            fr,via,to=(m.get(k,[]) for k in ('from','via','to'));kind=old_kind(t)
            if len(fr)!=1 or len(via)!=1 or len(to)!=1 or not(fr[0].startswith('w') and via[0].startswith('n') and to[0].startswith('w')):continue
            f,v,g=oidnum(fr[0],'w'),oidnum(via[0],'n'),oidnum(to[0],'w');key=(f&MASK,g&MASK,kind)
            if key not in targets:continue
            matches[key].append({'relation':oid,'from':f,'via':v,'to':g,'tags':t,'members':m,'policy':compile_shared(t,m),'opl':line.rstrip('\n')});viaids.add(v)
    return matches,ways,viaids

def resolve(rows,matches,ways,nodes):
    output=[]
    for r in rows:
        a,b,k=int(r['from_way_u32']),int(r['to_way_u32']),int(r['kind']);xy=(round(Decimal(r['lat'])*1000000),round(Decimal(r['lon'])*1000000)); candidates=[]
        for m in matches.get((a,b,k),[]):
            v=m['via'];p=nodes.get(v)
            if p is None or max(abs(x-y) for x,y in zip(p,xy))>1:continue
            cand=dict(m);cand['via_coordinates_e6']=p;cand['coordinate_exact']=p==xy
            for role,low in [('from',a),('to',b)]:
                w=ways.get(low,{}).get(m[role]);cand[role+'_way_present']=w is not None
                cand[role+'_via_indices']=[i for i,n in enumerate(w['nodes']) if n==v] if w else []
                cand[role+'_way_tags']=w['tags'] if w else None
                cand[role+'_access_policy']=way_policy(w['tags']) if w else None
                cand[role+'_low32_full_ids']=sorted(ways.get(low,{}))
            candidates.append(cand)
        collision=any(len(ways.get(l,{}))>1 for l in (a,b));state='NO_SOURCE_MATCH'
        if len(candidates)>1:state='AMBIGUOUS_SOURCE_MATCH'
        elif len(candidates)==1:
            c=candidates[0]
            if collision:state='LOW32_COLLISION'
            elif not c['coordinate_exact']:state='NEAR_COORDINATE_ONLY'
            elif not(c['from_way_present'] and c['to_way_present'] and c['from_via_indices'] and c['to_via_indices']):state='SOURCE_MEMBER_MISSING_OR_NOT_INCIDENT'
            elif c['policy']['status']=='BLOCK':state='SOURCE_POLICY_BLOCK'
            elif any(c[role+'_access_policy']['blockers'] for role in ('from','to')):state='SOURCE_ACCESS_BLOCK'
            else:state='IDENTITY_MATCH_DIRECTION_UNRESOLVED'
        elif collision:state='LOW32_COLLISION_NO_SOURCE_MATCH'
        output.append({'ntg':r,'state':state,'candidates':candidates,'low32_collision':collision,'legal_verdict':'UNRESOLVED_DO_NOT_DROP_RULE'})
    return output

def opl(pbf,types):
    proc=subprocess.Popen(['osmium','cat',str(pbf),*sum((['-t',t] for t in types),[]),'-f','opl'],stdout=subprocess.PIPE,text=True)
    try:
        yield from proc.stdout
    finally:
        proc.stdout.close()
        if proc.wait():raise RuntimeError('osmium failed')

def run(pbf,expected,csvfile,out):
    if digest(pbf)!=expected:raise ValueError('PBF SHA mismatch')
    rows=list(csv.DictReader(csvfile.open()));matches,ways,ids=collect(rows,opl(pbf,['way','relation']))
    nodes={}
    for line in opl(pbf,['node']):
        n=oidnum(line.split(' ',1)[0],'n')
        if n in ids:nodes[n]=coord(line)
    if digest(pbf)!=expected:raise ValueError('PBF changed during read')
    results=resolve(rows,matches,ways,nodes);summary={'status':'SOURCE_IDENTITY_LEDGER_NOT_LEGALITY','pbf_sha256':expected,'rows':len(results),'counts':dict(collections.Counter(r['state'] for r in results)),'publication_authorized':False,'legal_verdict':'UNRESOLVED'}
    out.mkdir(parents=True,exist_ok=False);(out/'matches.json').write_text(json.dumps(results,indent=2,ensure_ascii=False));(out/'summary.json').write_text(json.dumps(summary,indent=2));print(summary)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('pbf',type=Path);p.add_argument('sha');p.add_argument('csv',type=Path);p.add_argument('out',type=Path);a=p.parse_args();run(a.pbf,a.sha,a.csv,a.out)
