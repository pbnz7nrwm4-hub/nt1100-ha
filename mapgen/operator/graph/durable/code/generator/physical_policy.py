"""Conservative fixed vehicle envelopes for LAB only. No runtime dimension negotiation.
Values in metric tonnes and metres. Unknown limits never grant access.
"""
from decimal import Decimal, InvalidOperation
import re
PROFILE_ENVELOPES={
 'motorcar':{'maxweight':Decimal('3.5'),'maxweightrating':Decimal('3.5'),'maxaxleload':Decimal('3.5'),'maxheight':Decimal('2.5'),'maxwidth':Decimal('2.55'),'maxlength':Decimal('6')},
 'motorcycle':{'maxweight':Decimal('0.6'),'maxweightrating':Decimal('0.6'),'maxaxleload':Decimal('0.6'),'maxheight':Decimal('2.1'),'maxwidth':Decimal('1.3'),'maxlength':Decimal('3')},
}
LIMITS=set(PROFILE_ENVELOPES['motorcar'])|{'minweight'}
OTHER={'hgv','goods','bus','psv','coach','tourist_bus','emergency','agricultural','bicycle','foot','moped','mofa','hazmat','horse','trailer','caravan','motorhome','taxi'}
META={'signed','source','note','description','except'}   # words about the limit; except = whom it does not bind, the base limit is still checked

def number(raw,key):
    s=raw.strip().lower()
    # Decimal comma with one or two fractional digits, never thousands separators.
    if re.fullmatch(r'\d+,\d{1,2}\s*(?:t|kg|m|cm)?',s):s=s.replace(',','.')
    m=re.fullmatch(r'(\d+(?:\.\d+)?)\s*(t|kg|m|cm)?',s)
    if not m:return None
    n=Decimal(m[1]);u=m[2];mass=key in ('maxweight','maxweightrating','maxaxleload','minweight')
    if n<=0:return None
    if mass:return n/1000 if u=='kg' else n if u in (None,'t') else None
    return n/100 if u=='cm' else n if u in (None,'m') else None

NO_POSTED_VALUE={'unsigned','no_sign','no_indications'}
SCOPE_WORDS={'physical','legal','motorcar','motorcycle','motor_vehicle','vehicle','forward','backward'}
PUBLIC_ROADS={h+x for h in ('motorway','trunk','primary','secondary','tertiary') for x in ('','_link')}|{'unclassified','residential','living_street'}

def enough(raw,base,prof):
    v=raw.strip()
    if v in ('','none','no','default'):return True
    n=number(v,base);return n is not None and n>=PROFILE_ENVELOPES[prof].get(base,Decimal('Infinity'))

def every_value_enough(raw,base,ss,prof):
    """OF13: a limit per lane or per hour does not matter when each of its values lets this vehicle through:
    a lorry ban with exceptions, 3.8|3.3 m of height. One value below the envelope keeps it unknown."""
    if base=='minweight' or ss-SCOPE_WORDS-{'conditional','lanes'} or not ss&{'conditional','lanes'}:return False
    if 'conditional' in ss:
        clauses=re.split(r';(?![^(]*\))',raw)
        if not all('@' in c for c in clauses if c.strip()):return False
        values=[c.split('@',1)[0] for c in clauses if c.strip()]
    else:values=[raw]
    if 'lanes' in ss:values=[x for v in values for x in v.split('|')]
    return bool(values) and all(enough(v,base,prof) for v in values)

def width_lanes(tags,prof,direction,raw):
    """Ordinary legal width restriction on a single known one-way carriageway.
    No cross-scope lane intersection is inferred; physical restrictions still apply.
    """
    if any('conditional' in k.split(':') and k.startswith('oneway') for k in tags):return 'UNKNOWN','CONDITIONAL_DIRECTION'
    ow=next((tags[k] for k in ('oneway:'+prof,'oneway:motor_vehicle','oneway:vehicle','oneway') if k in tags),None)
    if ow not in ('yes','1','true','-1'):return 'UNKNOWN','WIDTH_LANES_DIRECTION_UNKNOWN'
    if (ow=='-1')!=(direction=='backward'):return 'PASS','OTHER_DIRECTION'
    if any('lanes' in k.split(':') and k!='maxwidth:lanes' and k.split(':')[0] in LIMITS|{'access','vehicle','motor_vehicle','motorcar','motorcycle','oneway'} for k in tags):return 'UNKNOWN','WIDTH_LANE_INTERSECTION_UNMODELED'
    count=tags.get('lanes:'+direction,tags.get('lanes',''));values=raw.split('|')
    if not count.isdigit() or int(count)!=len(values):return 'UNKNOWN','WIDTH_LANE_COUNT_MISMATCH'
    nums=[None if v.strip()=='none' else number(v,'maxwidth') for v in values]
    if any(n is None and v.strip()!='none' for v,n in zip(values,nums)):return 'UNKNOWN','WIDTH_LANE_VALUE_UNKNOWN'
    good=[i for i,n in enumerate(nums) if n is None or n>=PROFILE_ENVELOPES[prof]['maxwidth']]
    if not good:return 'CLOSED','ALL_LANES_TOO_NARROW'
    turn=tags.get('turn:lanes:'+direction,tags.get('turn:lanes',''))
    if turn:
        ts=turn.split('|')
        if len(ts)!=len(values):return 'UNKNOWN','WIDTH_TURN_LANE_COUNT_MISMATCH'
        allowed=set().union(*(set(ts[i].split(';')) for i in good))
        denied=set().union(*(set(ts[i].split(';')) for i in range(len(ts)) if i not in good))
        if denied-allowed-{'','none'}:return 'UNKNOWN','WIDTH_EXCLUSIVE_RESTRICTED_TURN'
    return 'PASS','LEGAL_WIDTH_AT_LEAST_ONE_USABLE_LANE'

def physical(tags,prof,direction):
    """Return (PASS/CLOSED/UNKNOWN, receipt). No conditional or exception is inferred.
    A known closure is not an unresolved blocker, but is still an explicit closed edge.
    """
    result='PASS';rows=[]
    for key,raw in sorted(tags.items()):
        base,*suffix=key.split(':')
        if base not in LIMITS:continue
        ss=set(suffix)
        if ss&META or ss&OTHER or ss&({'motorcar','motorcycle'}-{prof}) or ss&({'forward','backward'}-{direction}):continue
        # All applicable bounds are intersected, even if an override could relax one.
        exact_base=':'.join(x for x in key.split(':') if x!='conditional')
        if 'conditional' in ss and not ss-{'conditional','forward','backward','motorcar','motorcycle','motor_vehicle','vehicle'} and re.fullmatch(r'none\s*@\s*(?:\((?:destination|delivery|private|psv|marked)\)|destination|delivery|private|psv|marked)',raw.strip()) and number(tags.get(exact_base,''),base) is not None:
            state='PASS';reason='OPENING_EXCEPTION_IGNORED_KEEP_BASE_LIMIT'
        elif ss=={'delivery'} and raw=='none' and number(tags.get(base,''),base) is not None:
            state='PASS';reason='DELIVERY_EXCEPTION_IGNORED_KEEP_BASE_LIMIT'
        elif key=='maxweight:conditional' and raw.strip().casefold()=='nie dotyczy komunikacji miejskiej' and number(tags.get(base,''),base) is not None:
            state='PASS';reason='PUBLIC_TRANSPORT_EXCEPTION_IGNORED_KEEP_BASE_LIMIT'
        elif every_value_enough(raw,base,ss,prof):
            state='PASS';reason='EVERY_VALUE_WITHIN_LAB_ENVELOPE'
        elif not ss-SCOPE_WORDS and (raw in NO_POSTED_VALUE and base!='minweight' or raw=='below_default' and base=='maxheight') and tags.get('highway') in PUBLIC_ROADS and tags.get('tunnel')!='building_passage':
            # OF13: below_default = a public road under a bridge lower than 4 m without a sign; 34 such roads, a motorway among them. A low one has a sign; a gateway through a house does not, so it stays closed.
            state='PASS';reason='NO_POSTED_LIMIT_ON_PUBLIC_ROAD'
        elif key=='maxwidth:lanes':
            state,reason=width_lanes(tags,prof,direction,raw)
        elif base=='maxheight' and raw=='below_default' and not ss-{'legal'} and number(tags.get('maxheight:physical',''),base) is not None:
            state='PASS';reason='EXPLICIT_PHYSICAL_LIMIT_EVALUATED_SEPARATELY'
        elif ss-{'physical','legal','motorcar','motorcycle','motor_vehicle','vehicle','forward','backward'} or base=='minweight':state='UNKNOWN';reason='UNMODELED_LIMIT_SCOPE'
        elif raw in ('default','none') and base=='maxheight' and 'physical' not in ss:
            # Poland lab: default legal height 4 m. Not a guarantee of actual clearance.
            state='PASS';reason='PL_DEFAULT_LEGAL_HEIGHT_4M'
        else:
            n=number(raw,base)
            if n is None:state='UNKNOWN';reason='UNPARSED_LIMIT'
            else:
                state='PASS' if n>=PROFILE_ENVELOPES[prof][base] else 'CLOSED';reason='WITHIN_LAB_ENVELOPE' if state=='PASS' else 'OUTSIDE_LAB_ENVELOPE'
        rows.append({'key':key,'value':raw,'state':state,'reason':reason})
        if state=='UNKNOWN':result='UNKNOWN'
        elif state=='CLOSED' and result=='PASS':result='CLOSED'
    return result,rows


def mpf04_unknown_static_bound(tags,prof,direction):
    """MPF-04 explicit conservative refusal. No condition, lane or exception
    is inferred; evidence for an unknown ordinary static maximum only.
    Caller must independently verify binary closure and no prior access loss.
    """
    state,rows=physical(tags,prof,direction)
    if state!='UNKNOWN':return None
    bad=[r for r in rows if r['state']=='UNKNOWN']
    if not bad:return None
    allowed={'physical','legal','motorcar','motorcycle','motor_vehicle','vehicle','forward','backward'}
    if any(r['reason']!='UNPARSED_LIMIT' or r['key'].split(':')[0] not in PROFILE_ENVELOPES[prof] or set(r['key'].split(':')[1:])-allowed for r in bad):return None
    return bad
