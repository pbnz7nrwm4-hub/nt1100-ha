#!/usr/bin/env python3
"""Laboratory road attributes. Does not change GPS or native tunnel flags."""
import collections, importlib.util, itertools, json, os, re, sys, tempfile
from pathlib import Path


def attributes(tags):
    t=tags.get('tunnel'); b=tags.get('bridge'); s=(tags.get('surface') or '').split(':')[0]
    tunnel='road_tunnel' if t in ('yes','avalanche_protector') else 'building_passage' if t=='building_passage' else 'other' if t and t!='no' else 'none' if t=='no' else 'unknown'
    bridge='none' if b=='no' else 'bridge' if b in ('yes','viaduct','movable','aqueduct','cantilever','covered','trestle','suspension') else 'other' if b else 'unknown'
    if s in {'asphalt','concrete','concrete:plates','paved','paving_stones','sett','cobblestone'}: surface='paved'
    elif s in {'gravel','fine_gravel','compacted','pebblestone'}: surface='gravel'
    elif s in {'unpaved','ground','dirt','earth','sand','mud','grass','rock','woodchips','unhewn_cobblestone'} or tags.get('tracktype') in ('grade3','grade4','grade5'): surface='unpaved'
    else: surface='unknown'
    out={'tunnel_kind':tunnel,'bridge_kind':bridge,'surface_kind':surface}
    if tunnel=='road_tunnel':out['tunnel']=1
    if bridge=='bridge':out['bridge']=1
    if surface in ('gravel','unpaved'):out['unpaved']=1
    layer=tags.get('layer')
    if isinstance(layer,str) and re.fullmatch(r'-?\d{1,2}',layer) and -10<=int(layer)<=10:out['layer']=int(layer)
    return out


def features(path):
    with open(path,encoding='utf-8') as f:
        for line in f:
            line=line.strip().lstrip('\x1e')
            if line:yield json.loads(line)


def enrich(raw,legacy,dst):
    """Verify same ordered geometry before enriching: mismatch fails, never silently joins."""
    counts=collections.Counter(); source=(f for f in features(raw) if f.get('geometry',{}).get('type')=='LineString')
    with open(dst,'x',encoding='utf-8') as out:
        for a,b in itertools.zip_longest(source,features(legacy)):
            if a is None or b is None or a['geometry']!=b['geometry']:raise ValueError('road export alignment mismatch')
            tags=a.get('properties') or {}; props=b['properties']; extra=attributes(tags)
            if props.get('highway')!=tags.get('highway'):raise ValueError('road class mismatch')
            for k in ('tunnel','bridge','unpaved'):props.pop(k,None)
            props.update(extra)
            for k in ('tunnel_kind','bridge_kind','surface_kind'):counts[k+':'+extra[k]]+=1
            out.write(json.dumps(b,ensure_ascii=False)+'\n')
    return dict(counts)


def main():
    raw,dst=sys.argv[1:]; path=Path(__file__).with_name('apex-prep-vector.py')
    spec=importlib.util.spec_from_file_location('legacy_vector',path); mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    with tempfile.TemporaryDirectory() as t:
        legacy=Path(t)/'roads.jsonl';mod.main('roads',raw,str(legacy));print('BETA road attributes',json.dumps(enrich(raw,legacy,dst),sort_keys=True),flush=True)

if __name__=='__main__':main()
