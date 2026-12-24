"""Conservative compiler/ledger for common NTG1 restrictions. No runtime or format mutation.
A blocked relation is a release blocker, not permission to drop it.
"""
from collections import Counter
import argparse, hashlib, json, re, subprocess
from pathlib import Path
DENY={'no','private','agricultural','forestry','delivery','customers'}
ALLOW={'yes','designated','permissive','destination'}
NO={'no_left_turn','no_right_turn','no_straight_on','no_u_turn','no_entry','no_exit'}
ONLY={'only_left_turn','only_right_turn','only_straight_on','only_u_turn'}
PROFILES=('motorcar','motorcycle')
def access(tags,profile):
    for key in (profile,'motor_vehicle','vehicle','access'):
        if key in tags:return tags[key]
    return 'unknown'
def restriction(tags,profile):
    # Explicit profile restriction takes precedence; except suppresses generic scopes.
    if 'restriction:'+profile in tags:return tags['restriction:'+profile]
    exc=set(re.split(r'[;,\s]+',tags.get('except','').strip()))-{''}
    if exc & {profile,'motor_vehicle','vehicle'}:return None
    for k in ('restriction:motor_vehicle','restriction:vehicle','restriction'):
        if k in tags:return tags[k]
    return None
def compile_shared(tags,members):
    def block(reason):return {'status':'BLOCK','reason':reason,'records':[]}
    if tags.get('type','restriction')!='restriction':return block('unsupported_relation_type')
    if any('conditional' in k for k in tags):return block('conditional')
    if any(k.startswith('restriction:') and k not in {'restriction:motorcar','restriction:motorcycle','restriction:motor_vehicle','restriction:vehicle'} for k in tags):return block('unsupported_scope')
    a,b=(restriction(tags,p) for p in PROFILES)
    if a!=b:return block('profile_difference')
    if a is None:return block('no_proven_applicable_rule')
    if a not in NO|ONLY:return block('unsupported_kind')
    fr,via,to=(members.get(k,[]) for k in ('from','via','to'))
    if any(x.startswith('w') for x in via):return block('via_way')
    if len(via)!=1 or not re.fullmatch(r'n\d+',via[0]) or not fr or not to or any(not re.fullmatch(r'w\d+',x) for x in fr+to):return block('missing_or_complex_members')
    if (len(fr)!=1 and a!='no_entry') or (len(to)!=1 and a!='no_exit'):return block('complex_members')
    # NTG1 way identifiers cannot identify a directional U-turn on one way.
    if set(fr)&set(to):return block('same_way_direction_ambiguous')
    if any(int(x[1:])>0xffffffff for x in fr+to):return block('requires_u32_identity_proof')
    return {'status':'REPRESENTABLE_PENDING_REFERENCES','reason':'common_node_rule','records':[[int(via[0][1:]),int(f[1:]),int(t[1:]),1 if a in NO else 2] for f in fr for t in to]}
def way_policy(tags):
    a,b=(access(tags,p) for p in PROFILES)
    reasons=[]
    if a!=b:reasons.append('profile_difference')
    if any('conditional' in k and (k.startswith(('access','vehicle','motor','oneway'))) for k in tags):reasons.append('conditional_access_or_direction')
    if any(k.startswith('oneway:') for k in tags):reasons.append('profile_direction')
    if any(x not in DENY|ALLOW|{'unknown'} for x in (a,b)):reasons.append('unrecognized_access')
    return {'motorcar':a,'motorcycle':b,'blockers':reasons}
def parse_opl(line):
    # OPL uses %HEX% for escaped characters; retain original line for lossless evidence.
    def dec(s):return re.sub(r'%([0-9a-fA-F]+)%',lambda m:chr(int(m[1],16)),s)
    parts=line.rstrip('\n').split(' ');tags={};members={}
    for p in parts[1:]:
        if p.startswith('T'):
            for x in p[1:].split(','):
                if '=' in x:
                    k,v=x.split('=',1);tags[dec(k)]=dec(v)
        elif p.startswith('M'):
            for x in p[1:].split(','):
                if '@' in x:
                    ref,role=x.split('@',1);members.setdefault(dec(role),[]).append(ref)
    return parts[0],tags,members

def ledger(pbf,sha,out):
    h=hashlib.sha256()
    with open(pbf,'rb') as f:
        for chunk in iter(lambda:f.read(1048576),b''):h.update(chunk)
    if h.hexdigest()!=sha:raise ValueError('PBF SHA mismatch')
    out.mkdir(parents=True,exist_ok=False);counts=Counter()
    # Include every restriction and every highway with exceptional access/direction.
    with (out/'source-ledger.jsonl').open('w') as w:
        proc=subprocess.Popen(['osmium','cat',str(pbf),'-t','way','-t','relation','-f','opl'],stdout=subprocess.PIPE,text=True)
        try:
            for line in proc.stdout:
                oid,t,m=parse_opl(line)
                if oid.startswith('r') and (t.get('type')=='restriction' or t.get('type','').startswith('restriction:')):
                    result=compile_shared(t,m);counts['restriction_total']+=1;counts['restriction:'+result['reason']]+=1
                elif oid.startswith('w') and 'highway' in t:
                    result=way_policy(t);counts['highway_total']+=1
                    if not result['blockers']:continue
                    counts['way_blockers']+=1
                else:continue
                w.write(json.dumps({'id':oid,'tags':t,'members':m,'classification':result,'opl':line.rstrip('\n')},ensure_ascii=False)+'\n')
        finally:
            proc.stdout.close()
            if proc.wait():raise RuntimeError('osmium failed')
    (out/'summary.json').write_text(json.dumps({'pbf_sha256':sha,'counts':counts,'status':'SOURCE_LEDGER_ONLY','publication_authorized':False},indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('pbf',type=Path);p.add_argument('sha');p.add_argument('out',type=Path);a=p.parse_args();ledger(a.pbf,a.sha,a.out)
