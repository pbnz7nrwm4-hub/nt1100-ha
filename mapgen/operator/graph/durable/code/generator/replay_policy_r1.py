#!/usr/bin/env python3
"""Replay actual old blocker tags only, not a reconstruction of the regional graph."""
import argparse,collections,datetime as dt,json,zipfile
from pathlib import Path
from zoneinfo import ZoneInfo
from osm_graph2 import Compiler,Conditions,barrier_mode
from physical_policy import physical,PROFILE_ENVELOPES

def run(report,output):
 c=Compiler({}, {}, {}, {}, Conditions(1796083200,1827619200,ZoneInfo('Europe/Warsaw')))
 counts=collections.Counter();class_counts=collections.Counter();barriers={};missing=[];ids=set();unresolved=[]
 with zipfile.ZipFile(report) as z:
  for line in z.open('source-ledger.jsonl'):
   r=json.loads(line);s=r['status'];tags=r.get('tags',{})
   if s=='BLOCK_ACCESS_POLICY':
    m=[c.way_access(r['id'],tags,d) for d in ('forward','backward')];why=sorted({x for a in m for x in a[4]});status='STILL_UNRESOLVED' if why else 'RESOLVED_ACCESSIBLE' if any(a[3] for a in m) else 'RESOLVED_CLOSED'
    counts[status]+=1;class_counts[(tags.get('highway','?'),status)]+=1
    if why:unresolved.append({'id':r['id'],'tags':tags,'reasons':why})
   elif s=='BLOCK_BARRIER_ACCESS':
    barriers[(r['id'],r['profile'])]=tags
   elif s=='BLOCK_SOURCE_RELATION':
    for typ,i,role in r['members']:
     if typ=='way' and str(i) not in r['source_ways']:
      missing.append({'relation_id':r['id'],'way_id':i,'role':role});ids.add(i)
 bc=collections.Counter()
 for (i,p),t in sorted(barriers.items()):
  a=barrier_mode(t,p,'forward')[0];b=barrier_mode(t,p,'backward')[0];bc[a+' / '+b]+=1
 result={'scope':'real previous report tags only; no new graph or reachability proof','prior_way_blockers':sum(counts.values()),'way_tag_replay':dict(counts),'way_class_replay':[{ 'class':k[0],'decision':k[1],'count':v} for k,v in sorted(class_counts.items())],'prior_barrier_node_profile_pairs':len(barriers),'barrier_node_profile_direction_replay':dict(bc),'missing_ways_from_prior_report':missing,'unique_missing_way_ids':sorted(ids),'unresolved_way_reasons':dict(collections.Counter(y for x in unresolved for y in x['reasons'])),'profile_envelopes':{k:{a:str(b) for a,b in v.items()} for k,v in PROFILE_ENVELOPES.items()},'integration_authorized':False,'publication_authorized':False}
 Path(output).write_text(json.dumps(result,ensure_ascii=False,indent=2,sort_keys=True)+'\n');print(json.dumps({k:v for k,v in result.items() if k!='way_class_replay'},ensure_ascii=False,indent=2))
if __name__=='__main__':
 a=argparse.ArgumentParser();a.add_argument('report');a.add_argument('output');x=a.parse_args();run(x.report,x.output)
