"""Explain what the shared NTG format can and cannot encode. No consumer changes."""
DENIED={'no','private','agricultural','forestry','delivery','customers'}
def access(tags,vehicle):
 for k in (vehicle,'motor_vehicle','vehicle','access'):
  if tags.get(k):return tags[k]
 return 'unknown'
def classify(tags,members):
 if any('conditional' in k for k in tags):return 'conditional'
 if any(x.startswith('w') for x in members.get('via',[])):return 'via_way'
 if any(k in tags for k in ('restriction:motorcar','restriction:motorcycle','except')):return 'vehicle_specific'
 if len(members.get('from',[]))!=1 or len(members.get('to',[]))!=1 or len(members.get('via',[]))!=1:return 'complex_members'
 v=tags.get('restriction','')
 if not v.startswith(('no_','only_')):return 'unsupported_kind'
 return 'shared_node_candidate'

def graph_turn_audit(z):
 """Check serialized turn references against actual directed incoming/outgoing ways."""
 import collections
 from beta_acceptance import GRAPH_HEAD,NODE_REC,EDGE_REC,RESTR_REC
 incoming=collections.defaultdict(set); outgoing=collections.defaultdict(set); restrictions=[]
 for name in sorted(z.namelist()):
  if not (name.startswith('core/g_') and name.endswith('.ntg')):continue
  raw=z.read(name); _,_,_,y,x,n,m,b,r=GRAPH_HEAD.unpack_from(raw)
  off=GRAPH_HEAD.size; nodes=[NODE_REC.unpack_from(raw,off+i*NODE_REC.size) for i in range(n)]; off+=n*NODE_REC.size
  for i,node in enumerate(nodes):
   nxt=nodes[i+1] if i+1<n else (0,0,m,b)
   for j in (*range(node[2],nxt[2]),*range(m+node[3],m+nxt[3])):
    dy,dx,target,_,_,_,_,_,_,_,wid,_,_=EDGE_REC.unpack_from(raw,off+j*EDGE_REC.size)
    outgoing[(y,x,i)].add(wid);incoming[(y+dy,x+dx,target)].add(wid)
  off+=(m+b)*EDGE_REC.size
  for i in range(r):
   via,fr,to,kind=RESTR_REC.unpack_from(raw,off+i*RESTR_REC.size);restrictions.append(((y,x,via),fr,to,kind))
 bad=[]
 for v,fr,to,k in restrictions:
  if fr not in incoming[v] or to not in outgoing[v]:bad.append({'cell_node':v,'from':fr,'to':to,'kind':k,'from_present':fr in incoming[v],'to_present':to in outgoing[v]})
 return {'serialized_restrictions':len(restrictions),'directed_reference_ok':len(restrictions)-len(bad),'directed_reference_missing':len(bad),'only_turn_missing_outgoing_with_incoming':sum(x['kind']==2 and x['from_present'] and not x['to_present'] for x in bad),'examples':bad[:100],'consumer_route_comparison_executed':False,'publication_authorized':False}
