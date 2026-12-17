#!/usr/bin/env python3
"""Stage a lab-only derivative of a verified RC-01 package. No activation,
no replacement of client manifests or production distribution mechanism.
Only NTO files and core manifest change; rebuild exact original baseline first.
"""
import argparse, hashlib, json, shutil, zipfile, zlib, copy
from pathlib import Path
from final_gate import validate, digest, unique_json
from overlay_audit import audit

def canonical(x):return json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
def generation(man,side):
    obj={'engine':'native_ntg','pbf_sha256':side['poi_sources']['osm']['pbf_sha256'],'format':man['graph']['format'],'files':{n:side['files']['core/'+n] for n,_,_ in man['graph']['cells']},'shortcut_files':{n:side['files']['core/'+n] for n,_,_ in man['siec']['cells']}}
    return hashlib.sha256(canonical(obj)).hexdigest()
def descriptor(raw):return {'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}
def need(ok,msg):
    if not ok:raise ValueError(msg)
def bind(path,side):
    with zipfile.ZipFile(path) as z:man=unique_json(z.read('core/manifest.json'))
    need(generation(man,side)==side['graph_generation_id'],'graph_generation_id mismatch')
    return man

def delta(old,new,oldside,newside):
    oldman=bind(old,oldside);newman=bind(new,newside)
    need(set(oldside['files'])==set(newside['files']),'changed inventory')
    changed={n for n in oldside['files'] if oldside['files'][n]!=newside['files'][n]}
    expected={'core/manifest.json'}|{'core/'+n for n,_,_ in oldman['siec']['cells']}
    need(changed==expected,'unexpected changed files '+str(sorted(changed^expected)))
    need({k:v for k,v in oldman.items() if k!='siec'}=={k:v for k,v in newman.items() if k!='siec'},'unrelated core manifest changed')
    for key in ('poi_generation_id','cartography_generation_id','poi_sources','poi_stats'):
        need(oldside[key]==newside[key],key+' changed')
    need(oldside['graph_generation_id']!=newside['graph_generation_id'],'stale graph generation')
    return {'changed_files':sorted(changed),'unchanged_files':len(oldside['files'])-len(changed),'ntg_identical':True,'poi_identical':True,'cartography_identical':True,'old_graph_generation_id':oldside['graph_generation_id'],'new_graph_generation_id':newside['graph_generation_id']}

def stage(base,oldside,caps,rebuilt,dest):
    need(not dest.exists(),'destination already exists'); dest.mkdir(parents=True)
    old=unique_json(oldside.read_bytes()); c=unique_json(caps.read_bytes())
    validate(base,old,c); man=bind(base,old)
    evidence=unique_json((rebuilt/'rebuild.json').read_bytes())
    need(evidence['status']=='PASS_LAB_BASELINE_REPRODUCED' and all(v['match'] for v in evidence['baseline'].values()),'baseline not reproduced')
    names=[n for n,_,_ in man['siec']['cells']]
    need(set(names)==set(evidence['baseline'])=={p.name for p in rebuilt.glob('*.nto')},'NTO file set mismatch')
    payload={}
    for n in names:
        need(evidence['baseline'][n]['original_sha256']==old['files']['core/'+n]['sha256'],'baseline NTO hash mismatch')
        raw=(rebuilt/n).read_bytes();payload['core/'+n]=raw
        need(evidence['candidate_sha256'][n]==descriptor(raw)['sha256'],'candidate NTO hash mismatch')
    man['siec']['cells']=[[n,len(payload['core/'+n]),zlib.crc32(payload['core/'+n])] for n in names]
    man['siec']['bytes']=sum(x[1] for x in man['siec']['cells'])
    payload['core/manifest.json']=canonical(man)+b'\n'
    # Use existing package structure, preserve original ZIP member metadata and all other bytes.
    output=dest/'map-LAB.zip';tmp=dest/'map-LAB.zip.part'
    with zipfile.ZipFile(base) as src,zipfile.ZipFile(tmp,'x',allowZip64=True) as dst:
        for entry in src.infolist():
            info=copy.copy(entry)
            if entry.filename in payload:dst.writestr(info,payload[entry.filename])
            elif entry.is_dir():dst.writestr(info,b'')
            else:
                with src.open(entry) as i,dst.open(info,'w',force_zip64=entry.file_size>=2**31) as o:shutil.copyfileobj(i,o,1024*1024)
    new=copy.deepcopy(old)
    for n,r in payload.items():new['files'][n]=descriptor(r)
    new['package']={'bytes':tmp.stat().st_size,'sha256':digest(tmp)}
    new['core_manifest_sha256']=new['files']['core/manifest.json']['sha256'];new['graph_generation_id']=generation(man,new)
    new['publication_authorized']=False
    result=validate(tmp,new,c);comparison=delta(base,tmp,old,new)
    overlay=audit(tmp,Path(__file__).parent/'siec-original-shortcuts.py.txt')
    need(overlay['statistics']['files']==len(names),'NTO audit count')
    (dest/'candidate-generations.json').write_bytes(canonical(new)+b'\n');(dest/'structural-gate.json').write_text(json.dumps(result,indent=2));(dest/'delta.json').write_text(json.dumps(comparison,indent=2));(dest/'overlay-gate.json').write_text(json.dumps(overlay,indent=2));tmp.rename(output)
    print(json.dumps({'status':'PASS_LAB_STRUCTURAL','package':new['package'],'delta':comparison,'overlay_statistics':overlay['statistics']},indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('map',type=Path);p.add_argument('sidecar',type=Path);p.add_argument('caps',type=Path);p.add_argument('rebuilt',type=Path);p.add_argument('out',type=Path);a=p.parse_args();stage(a.map,a.sidecar,a.caps,a.rebuilt,a.out)
