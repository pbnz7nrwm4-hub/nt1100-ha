"""MAP R4: deterministic source normalization, Poland lab policy v1.
No implied public access for driveways or emergency roads; unknown never grants.
The profile masks are a generator input, not a proof of legal road status.
"""
from physical_policy import physical
PROFILES=((1,'motorcar'),(2,'motorcycle'))
ALLOW={'yes','designated','permissive','discouraged'}
DEST={'destination'}
DENY={'no','private','permit','agricultural','forestry','delivery','customers','use_sidepath','restricted','emergency','residents','bus','psv','staff','official','licence','license','private;delivery'}
DEFAULT_ROADS={'motorway','motorway_link','trunk','trunk_link','primary','primary_link','secondary','secondary_link','tertiary','tertiary_link','unclassified','residential','living_street','service','track'}
# Track/road with unspecified access are not granted access by this conservative policy.
DEFAULT_DENY={'construction','proposed','footway','cycleway','pedestrian','path','steps','bridleway','corridor','platform','raceway','escape'}
YES={'yes','1','true'}; NO={'no','0','false'}
# MPF-01/02: source highway is never changed. Only NTG2 cost projection.
MPF_NONMOTOR={'footway','path','pedestrian','cycleway','bridleway'}
MPF_HARD_CLOSED={'construction','proposed','steps','corridor','platform','raceway','escape','emergency_access'}
MPF_MOTOR_GRANTS={'yes','designated','permissive','destination'}

def motor_scope(key):
    return bool(key and key.split(':')[0] in ('motorcar','motorcycle','motor_vehicle'))

def mpf_mapping_candidate(tags):
    if tags.get('highway') not in MPF_NONMOTOR or tags.get('route')=='ferry' or tags.get('service')=='emergency_access':return False
    # Include explicitly scoped but unrecognized or conditional values for conservative evaluation;
    # never let a generic access or vehicle permission create the geometry.
    return any(motor_scope(k) and (v not in DENY or 'conditional' in k.split(':')) for k,v in tags.items())

def mpf_class_closed(tags):
    hw=tags.get('highway')
    if tags.get('route')=='ferry':return False
    if hw in MPF_HARD_CLOSED or tags.get('service')=='emergency_access':return True
    # MPF-01: an ordinary pedestrian lift is not a motor route. Explicit or
    # conditional motor claims on an unsupported lift still require review.
    if hw=='elevator':
        return not any(motor_scope(k) and (v not in DENY or 'conditional' in k.split(':')) for k,v in tags.items())
    return hw in MPF_NONMOTOR and not mpf_mapping_candidate(tags)


def directional_value(tags,profile,direction):
    for key in (profile,'motor_vehicle','vehicle','access'):
        for k in (key+':'+direction,key):
            if k in tags:return tags[k],k
    return None,None

def one_way(tags,profile):
    for k in ('oneway:'+profile,'oneway:motor_vehicle','oneway:vehicle','oneway'):
        if k in tags:
            v=tags[k];return (1 if v in YES else -1 if v=='-1' else 0 if v in NO or v=='alternating' else None),k   # alternating = both ways in turn (lights, a narrow bridge)
    return (1 if tags.get('highway') in ('motorway','motorway_link') or tags.get('junction') in ('roundabout','circular') else 0),'class_default'

def policy(tags,mpf=False):
    hw=tags.get('highway'); svc=tags.get('service'); blockers=set(); result={}; evidence=[]
    # Conditional tags are never compiled as unconditional grants. Actual NTC2 compilation must resolve them.
    conditional=any(':conditional' in k and k.startswith(('motorcar','motorcycle','motor_vehicle','vehicle','access','oneway')) for k in tags)
    if conditional:blockers.add('CONDITIONAL_REQUIRES_NTC2')
    for direction,sign in (('forward',1),('backward',-1)):
        access=dest=0
        for bit,prof in PROFILES:
            raw,key=directional_value(tags,prof,direction); ow,owkey=one_way(tags,prof); limit,physical_receipt=physical(tags,prof,direction)
            if hw in ('construction','proposed','raceway','escape') or svc=='emergency_access' or (mpf and hw in MPF_HARD_CLOSED):mode=0;reason='HARD_CLASS_DENY'
            elif limit=='UNKNOWN':mode=0;reason='UNMODELED_PHYSICAL_LIMIT';blockers.add(reason)
            elif limit=='CLOSED':mode=0;reason='PHYSICAL_LIMIT_CLOSED'
            elif raw in DENY:mode=0;reason='EXPLICIT_DENY'
            elif raw in ALLOW or raw in DEST:
                # Explicit grants on pedestrian or unknown classes require an explicit supported graph class mapping.
                if hw in DEFAULT_ROADS:mode=2 if raw in DEST else 1;reason='EXPLICIT_GRANT'
                elif mpf and hw in MPF_NONMOTOR and motor_scope(key) and raw in MPF_MOTOR_GRANTS:mode=2 if raw in DEST else 1;reason='MPF_EXPLICIT_MOTOR_GRANT'
                elif mpf and hw in MPF_NONMOTOR and not motor_scope(key):mode=0;reason='MPF_NONMOTOR_DEFAULT_DENY'
                elif mpf and hw in MPF_NONMOTOR:mode=0;reason='UNKNOWN_ACCESS';blockers.add(reason)
                else:mode=0;reason='CLASS_MAPPING_REQUIRED';blockers.add(reason)
            elif raw is not None:mode=0;reason='UNKNOWN_ACCESS';blockers.add(reason)
            elif hw in DEFAULT_DENY:mode=0;reason='CLASS_DEFAULT_DENY'
            elif hw not in DEFAULT_ROADS or hw in ('track','road') or svc=='driveway':mode=0;reason='NO_PUBLIC_ACCESS_EVIDENCE';blockers.add(reason)
            else:mode=1;reason='POLICY_CLASS_DEFAULT' # includes parking_aisle; not a legal survey
            if ow is None:mode=0;reason='UNKNOWN_DIRECTION';blockers.add(reason)
            elif ow and ow!=sign:mode=0;reason='DIRECTION_DENY'
            if mode:access|=bit
            if mode==2:dest|=bit
            evidence.append({'direction':direction,'profile':prof,'mode':mode,'access_key':key,'access_value':raw,'direction_key':owkey,'reason':reason,'physical_state':limit,'physical_receipt':physical_receipt})
        result[direction]={'access_mask':access,'destination_mask':dest}
    if any(x['access_mask'] in (1,2) or x['destination_mask'] in (1,2) for x in result.values()):blockers.add('PROFILE_DIFFERENCE_REQUIRES_NTG2')
    return {**result,'blockers':sorted(blockers),'evidence':evidence}

def legacy_shared(tags):
    """Opt-in LAB compatibility projection. Never widen a conditional/profile-specific edge in NTG1."""
    r=policy(tags); f,b=r['forward'],r['backward']
    if r['blockers']:return None
    if not(f['access_mask'] or b['access_mask']):return None
    if f['access_mask'] not in (0,3) or b['access_mask'] not in (0,3):return None
    if f['access_mask'] and b['access_mask'] and f['destination_mask']!=b['destination_mask']:return None
    return {'oneway':'no' if f['access_mask'] and b['access_mask'] else 'yes' if f['access_mask'] else '-1','access':'destination' if f['destination_mask'] or b['destination_mask'] else 'yes'}

MOTOR_SCOPES={'vehicle','motor_vehicle','motorcar','motorcycle'}
NONMOTOR_DEFAULT_CLASSES={'footway','path','pedestrian','cycleway','steps','bridleway','corridor','platform'}
def nonmotor_default_closed(tags):
    """No explicit or conditional motor permission. Unknown motor tags are NOT absence.
    A generic access grant on a nonmotor class cannot by itself authorize a car.
    Do not classify ferry or any unknown class here.
    """
    if tags.get('highway') not in NONMOTOR_DEFAULT_CLASSES or tags.get('route')=='ferry':return False
    if any(k.split(':')[0] in MOTOR_SCOPES for k in tags):return False
    if any(k.split(':')[0] in ('access','oneway') and ('conditional' in k.split(':') or 'lanes' in k.split(':') or k not in ('access','oneway')) for k in tags):return False
    return tags.get('access') in ALLOW|DEST|DENY
