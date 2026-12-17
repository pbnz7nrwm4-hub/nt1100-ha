#!/usr/bin/env python3
"""Mandatory candidate-only gate. Does not authorize activation."""
import argparse,json,zipfile
from pathlib import Path
from final_gate import validate,unique_json,require
from stage_candidate import bind
from overlay_audit import audit

def run(path,side,caps):
    s=unique_json(side.read_bytes());c=unique_json(caps.read_bytes())
    man=bind(path,s); result=validate(path,s,c)
    expected={n for n,_,_ in man['siec']['cells']}; require(bool(expected),'NTO required in R3 candidate')
    with zipfile.ZipFile(path) as z:
        require(expected=={Path(n).name for n in z.namelist() if n.startswith('core/') and n.endswith('.nto')},'NTO file set mismatch')
    overlay=audit(path,Path(__file__).parent/'siec-original-shortcuts.py.txt')
    require(overlay['statistics']['files']==len(expected),'NTO count mismatch')
    return {'status':'PASS_LAB_PIPELINE_GATE','structural':result,'overlay':{k:v for k,v in overlay.items() if k!='changed_probes'},'publication_authorized':False,'integration_authorized':False,'semantic_gate':'OPEN_D1_AND_SOURCE'}
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('map',type=Path);p.add_argument('sidecar',type=Path);p.add_argument('caps',type=Path);p.add_argument('out',type=Path);a=p.parse_args();d=run(a.map,a.sidecar,a.caps);a.out.write_text(json.dumps(d,indent=2));print(d['status'])
