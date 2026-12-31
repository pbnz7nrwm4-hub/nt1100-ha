"""Way-level projection of lane access, never a lane-level routing guarantee.
An explicit common usable lane can preserve existing way permission. No grant
from a lane tag alone; ambiguity, conditional lanes and exclusive restricted
turn indications remain blockers. The A01 balanced proof is restricted to two known motor lanes.
"""
from access_policy import ALLOW,DENY,one_way
SCOPES=('access','vehicle','motor_vehicle','motorcar','motorcycle')

def balanced_cycle_lanes(tags,profile):
    """A01: prove at least one motor lane per direction without inventing lane order.

    This is deliberately limited to a two-way road with exactly two motor lanes,
    identical nonmotor-only outside lanes and a symmetric access projection.
    No inferred turn rule, centre lane, conditional lane, or lane-specific limit.
    """
    ow,_=one_way(tags,profile)
    if ow!=0 or tags.get('lanes')!='2':return False
    if tags.get('lanes:forward','1')!='1' or tags.get('lanes:backward','1')!='1':return False
    if any(k.startswith(('turn','change','destination:lanes','connectivity','maxwidth:lanes','maxheight:lanes','maxweight:lanes')) or ('conditional' in k.split(':')) or (k.startswith('lanes:') and k not in ('lanes:forward','lanes:backward')) for k in tags):return False
    lane_keys={k for k in tags if 'lanes' in k.split(':') and k.split(':')[0] in SCOPES+('oneway','bicycle','bus','psv','hgv','taxi','motor_vehicle','motorcar','motorcycle')}
    if lane_keys!={'access:lanes','bicycle:lanes'}:return False
    # The OSM lane count excludes bicycle-only lanes; both dual-track lanes
    # explicitly allow access, and both outside slots explicitly exclude it.
    return tags['access:lanes'].split('|')==['no','yes','yes','no'] and tags['bicycle:lanes'].split('|')==['designated','no','no','designated']

def lane_count_explained(tags,scope,direction,ow,vals,count):
    """Only a directional list, or an unambiguous one-way list. Count excludes
    bicycle-only slots; an explicitly denied motor lane cannot be used as proof.
    """
    if count is None or not count.isdigit():return False
    key='bicycle:lanes:'+direction
    if key not in tags and ow==(1 if direction=='forward' else -1):key='bicycle:lanes'
    bike=tags.get(key,'').split('|')
    if len(bike)!=len(vals) or scope not in SCOPES:return False
    excluded=[i for i,(b,v) in enumerate(zip(bike,vals)) if b=='designated' and v.strip() in DENY]
    return bool(excluded) and int(count)==len(vals)-len(excluded)


def explicit_cycle_partition(tags,key,direction,ow,modes):
    if ow is None or not key.endswith(':'+direction):return False
    bike=tags.get('bicycle:lanes:'+direction,'').split('|')
    return len(bike)==len(modes) and all((v=='CLOSED')==(b=='designated') for v,b in zip(modes,bike)) and any(v=='PASS' for v in modes) and not any('conditional' in k.split(':') for k in tags)

def lane_access(tags,profile,direction):
    """OF13 (31.12.2026): a bus lane does not close the street. When the strict projection cannot line up lanes and arrows, one lane that is
    open to this vehicle in the most specific list is enough. The route engine of the add-on does not read lane access at all."""
    state,rows=strict_lane_access(tags,profile,direction)
    if state!='UNKNOWN':return state,rows
    ow,_=one_way(tags,profile);sign=1 if direction=='forward' else -1
    if ow is None or any('lanes' in k.split(':') and ('conditional' in k.split(':') and k.split(':')[0] in SCOPES or k.startswith('oneway')) for k in tags):return state,rows
    for scope in (profile,'motor_vehicle','vehicle','access'):
        key=next((k for k in (scope+':lanes:'+direction,scope+':lanes') if k in tags),None)
        if key is None or key.endswith(':lanes') and ow==-sign:continue
        base=tags.get(scope+':'+direction,tags.get(scope,'yes'))
        if any((v.strip() or base) in ALLOW for v in tags[key].split('|')):return 'PASS',[(key,tags[key],'ONE_OPEN_LANE')]
        return state,rows
    return state,rows

def strict_lane_access(tags,profile,direction):
    if balanced_cycle_lanes(tags,profile):return 'PASS',[('access:lanes',tags['access:lanes'],'A01_TWO_MOTOR_LANES_BIDIRECTIONAL_CYCLE_ONLY_OUTSIDE')]
    relevant=[]; ow,_=one_way(tags,profile); sign=1 if direction=='forward' else -1
    rows=[]
    for key,value in sorted(tags.items()):
        parts=key.split(':');scope=parts[0]
        if 'lanes' not in parts or scope not in SCOPES+('oneway',):continue
        if scope in ('motorcar','motorcycle') and scope!=profile:continue
        if ('forward' in parts and direction=='backward') or ('backward' in parts and direction=='forward'):continue
        if scope=='oneway' or parts[1:] not in (['lanes'],['lanes','forward'],['lanes','backward']):return 'UNKNOWN',[(key,value,'UNSUPPORTED_SCOPE')]
        if len(parts)==2 and (ow not in (1,-1) or any(k.startswith('oneway') and 'conditional' in k.split(':') for k in tags)):return 'UNKNOWN',[(key,value,'UNASSIGNED_TWO_WAY_LANES')]
        if len(parts)==2 and ow==-sign:continue
        # Do not combine a general and directional list unless they agree.
        count=tags.get('lanes:'+direction,tags.get('lanes') if ow in (1,-1) else None)
        vals=value.split('|')
        if count is not None and (not count.isdigit() or int(count)!=len(vals)) and not lane_count_explained(tags,scope,direction,ow,vals,count):return 'UNKNOWN',[(key,value,'LANE_COUNT_MISMATCH')]
        modes=[]
        for v in vals:
            v=v.strip()
            if not v:v=tags.get(scope+':'+direction,tags.get(scope,''))
            modes.append('PASS' if v in ALLOW else 'DESTINATION' if v=='destination' else 'CLOSED' if v in DENY else 'UNKNOWN')
        rows.append((key,value,modes,count))
    if not rows:return 'PASS',[]
    if any('UNKNOWN' in m for _,_,m,_ in rows):return 'UNKNOWN',[(k,v,'UNKNOWN_LANE_VALUE') for k,v,_,_ in rows]
    rank={'CLOSED':0,'DESTINATION':1,'PASS':2}
    if all(len(set(m))==1 for _,_,m,_ in rows):
        relevant=[(k,v,m[0]) for k,v,m,_ in rows]
        return min((x[2] for x in relevant),key=rank.get),relevant
    # Mixed lists need explicit lane count and identical indexing across scopes.
    if any(c is None and not explicit_cycle_partition(tags,k,direction,ow,m) for k,_,m,c in rows) or len({len(m) for _,_,m,_ in rows})!=1:
        return 'UNKNOWN',[(k,v,'MIXED_LANES_UNPROVEN_ALIGNMENT') for k,v,_,_ in rows]
    merged=[min(ms,key=rank.get) for ms in zip(*(m for _,_,m,_ in rows))]
    usable=[i for i,m in enumerate(merged) if m!='CLOSED']
    if not usable:return 'CLOSED',[(k,v,'NO_COMMON_USABLE_LANE') for k,v,_,_ in rows]
    # A restricted lane with unique indicated turn is not representable in this graph.
    if ow==0 and 'turn:lanes' in tags and any(m=='CLOSED' for m in merged):return 'UNKNOWN',[(k,v,'UNASSIGNED_TWO_WAY_TURN_LIST') for k,v,_,_ in rows]
    if ow==sign and 'turn:lanes:'+direction in tags and 'turn:lanes' in tags and tags['turn:lanes:'+direction]!=tags['turn:lanes']:return 'UNKNOWN',[(k,v,'CONFLICTING_TURN_LIST') for k,v,_,_ in rows]
    turn=tags.get('turn:lanes:'+direction,tags.get('turn:lanes','') if ow==sign else '')
    if turn:
        ts=turn.split('|')
        if len(ts)!=len(merged):return 'UNKNOWN',[(k,v,'TURN_LANE_ALIGNMENT_UNKNOWN') for k,v,_,_ in rows]
        allowed=set().union(*(set(ts[i].split(';')) for i in usable))
        excluded=set().union(*(set(ts[i].split(';')) for i,m in enumerate(merged) if m=='CLOSED'))
        # A merge arrow on an inaccessible ending lane is not an exclusive
        # intersection maneuver. Only remove it from the comparison if its
        # adjacent target is a known usable lane and change tags do not conflict.
        exclusive=excluded-allowed-{'','none'}
        for arrow,delta,denials in [('merge_to_left',-1,{'no','not_left','only_right'}),('merge_to_right',1,{'no','not_right','only_left'})]:
            if arrow not in exclusive:continue
            change=tags.get('change:lanes:'+direction,tags.get('change:lanes','') if ow==sign else '')
            ch=change.split('|') if change else None
            sources=[i for i,m in enumerate(merged) if m=='CLOSED' and arrow in ts[i].split(';')]
            if sources and all(set(ts[i].split(';'))<={arrow,'','none'} and i+delta in usable for i in sources) and (not ch or len(ch)==len(merged) and all(ch[i] not in denials and ch[i] in ('','yes','only_left','only_right','not_left','not_right') for i in sources)):
                exclusive.remove(arrow)
        if exclusive:return 'UNKNOWN',[(k,v,'EXCLUSIVE_RESTRICTED_TURN') for k,v,_,_ in rows]
    # Destination-only lane cannot be used to prove an unrestricted turn.
    if any(merged[i]=='DESTINATION' for i in usable):state='DESTINATION'
    else:state='PASS'
    return state,[(k,v,'COMMON_USABLE_LANE_'+state) for k,v,_,_ in rows]
