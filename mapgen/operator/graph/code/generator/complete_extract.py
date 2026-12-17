"""CT100: stage a new restriction-complete extract from ONE pinned parent PBF.
Never writes parent or production directories. Requires osmium; no download.
New extract is NOT the original RC-01 PBF unless SHA matches exactly.
"""
import argparse,hashlib,json,subprocess,re
from pathlib import Path

def digest(p):
    h=hashlib.sha256()
    with open(p,'rb') as f:
        for b in iter(lambda:f.read(1<<20),b''):h.update(b)
    return h.hexdigest()
def commands(parent,bbox,out,types):
    return [ ['osmium','extract','--set-bounds','-b',bbox,'-s','smart','-S','types='+','.join(sorted(set(types)|{'restriction','multipolygon'})),str(parent),'-o',str(out/'region.osm.pbf')], ['osmium','tags-filter',str(out/'region.osm.pbf'),'r/type=restriction*','-o',str(out/'restriction-closure.osm.pbf')], ['osmium','check-refs','-r',str(out/'restriction-closure.osm.pbf')]]
def run(parent,expected,bbox,out):
    parent=Path(parent).resolve();out=Path(out).resolve();assert not out.exists(),'output exists';assert parent.is_file() and digest(parent)==expected,'parent SHA mismatch';out.mkdir(parents=True)
    stat=parent.stat();types={'restriction'};cmd=['osmium','cat',str(parent),'-t','relation','-f','opl']
    with subprocess.Popen(cmd,stdout=subprocess.PIPE,text=True) as p:
        for line in p.stdout:
            for part in line.split(' '):
                if part.startswith('T'):
                    for kv in part[1:].split(','):
                        if kv.startswith('type=restriction'):
                            t=kv.split('=',1)[1].strip()
                            if not re.fullmatch(r'restriction(?::[A-Za-z0-9_]+)*',t):raise ValueError('unsupported restriction type spelling')
                            types.add(t)
        if p.wait():raise RuntimeError('parent relation scan failed')
    receipt={'parent_sha256':expected,'bbox_wsen':bbox,'restriction_types':sorted(types),'status':'NOT_RUN','publication_authorized':False,'integration_authorized':False}
    try:
        with (out/'extract.log').open('w') as log:
            for cmd in commands(parent,bbox,out,types):
                log.write(json.dumps(cmd)+'\n');log.flush();subprocess.run(cmd,check=True,stdout=log,stderr=subprocess.STDOUT)
        after=parent.stat();assert (stat.st_ino,stat.st_size,stat.st_mtime_ns)==(after.st_ino,after.st_size,after.st_mtime_ns) and digest(parent)==expected,'parent changed'
        receipt['candidate_pbf_sha256']=digest(out/'region.osm.pbf');receipt['status']='PASS_REFERENCE_CLOSURE';receipt['original_rc01']=receipt['candidate_pbf_sha256']=='b40b293aaf20ee97361f57583aa49fb32cd7e2d412e17d88687c1ae18313cf59'
    except Exception as e:receipt['status']='BLOCK';receipt['error']=str(e);raise
    finally:(out/'receipt.json').write_text(json.dumps(receipt,indent=2)+'\n')
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('parent');p.add_argument('expected_sha256');p.add_argument('bbox');p.add_argument('out');a=p.parse_args();run(a.parent,a.expected_sha256,a.bbox,a.out)
