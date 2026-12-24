#!/usr/bin/env python3
"""Generate preview variants while preserving existing layer IDs/source contract."""
import json,sys
from pathlib import Path


def transform(data,variant):
    if variant not in ('moto-day','moto-night','car-day','car-night'):raise ValueError('invalid variant')
    moto=variant.startswith('moto'); night=variant.endswith('night'); ls=data['layers']; by={l['id']:l for l in ls}
    if len(by)!=len(ls):raise ValueError('duplicate layer ID')
    for key in ('mid','mid-casing'):
        l=by[key]; l['filter'][2][1].append('tertiary_link')
    for key in ('mid','mid-casing','min','min-casing','maj','maj-casing'):
        l=by[key];l['minzoom']=6 if key.startswith('maj') else 8 if key.startswith('mid') else 11
    by['road-ref-motorway']['minzoom']=6
    by['fuel']['minzoom']=12
    if moto:
        by['mid']['paint']['line-color']='#ddd3a6' if night else '#fff0bd'
        by['min']['paint']['line-color']='#aeb8bf' if night else '#ffffff'
        by['mid']['paint']['line-width']=['interpolate',['exponential',1.6],['zoom'],12,3,18,24]
        by['mid-casing']['paint']['line-width']=['interpolate',['exponential',1.6],['zoom'],12,4.2,18,26.4]
    by['maj']['paint']['line-color']=['match',['get','highway'],['motorway','motorway_link'], '#bb9b64' if night else '#efb95f',['trunk','trunk_link'],'#afaa78' if night else '#f7d985','#b6ad86' if night else '#fbe48a']
    # Render overlay after road fills; don't touch navigation camera or layer visibility controls.
    for name in ('dod-gruntowe','dod-tunele'):
        ls.remove(by[name]); ls.insert(ls.index(by['building']),by[name])
    by['dod-tunele']['paint']['line-dasharray']=[2,2]
    by['dod-tunele']['paint']['line-width']=['interpolate',['linear'],['zoom'],12,1.5,18,5]
    by['dod-tunele']['paint']['line-opacity']=0.9
    by['dod-tunele']['paint']['line-color']='#dedede' if night else '#666b70'
    track={'id':'beta-track','type':'line','source':'apex','source-layer':'roads','minzoom':12,'filter':['==',['get','highway'],'track'],'paint':{'line-color':'#bd9c72' if night else '#a07a4e','line-width':['interpolate',['linear'],['zoom'],12,1,18,5],'line-dasharray':[2,2]}}
    bridge={'id':'beta-bridge','type':'line','source':'apex','source-layer':'roads','minzoom':13,'filter':['==',['get','bridge'],1],'paint':{'line-color':'#e0dbd0' if night else '#68635b','line-width':['interpolate',['linear'],['zoom'],13,0.8,18,2]}}
    for l in (track,bridge):ls.insert(ls.index(by['building']),l)
    data['sources']['apex']['attribution']='© OpenStreetMap contributors · Overture Maps Foundation and source providers (see candidate evidence)'
    return data

if __name__=='__main__':
    src,dst,variant=sys.argv[1:];data=transform(json.loads(Path(src).read_text()),variant);Path(dst).write_text(json.dumps(data,ensure_ascii=False,separators=(',',':')))
