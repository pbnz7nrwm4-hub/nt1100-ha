#!/usr/bin/env python3
"""Explicit versioned country snapshot. No auto-latest or release activation."""
import argparse,json,os,pathlib,re,shlex,sys
P=pathlib.Path;H=P(__file__).resolve().parent
PINS=json.loads((H/'graph/PINS.json').read_text())
def need(ok,msg):
 if not ok:raise ValueError(msg)
def pbf_root_ok(path):
 """mapgen 2 (17.12.2026, Mac): jedyna zmiana w kodzie operatora. Oprócz dawnych /var/tmp i /mnt przyjmuje PBF tylko z katalogu
 jawnie podanego w APEX_PBF_ROOT (mapgen: BASE/zasoby/osm), te same dozwolone znaki. Tożsamość (sha256, bajty, nagłówek, czas) bez zmian."""
 r=os.environ.get('APEX_PBF_ROOT','')
 if not r or not os.path.isabs(r) or '..' in r:return False
 r=r.rstrip('/')+'/'
 return path.startswith(r) and re.fullmatch(r'/[A-Za-z0-9._/-]+\.pbf',path) is not None and '/' not in path[len(r):]
def read_spec(path):
 s=json.loads(P(path).read_text());need(s.get('schema')=='apex-map-lab-build-inputs/1' and s.get('scope')=='POLAND_COUNTRY_LAB','input schema/scope');need(s.get('publication_authorized') is False and s.get('not_for_navigation') is True,'LAB only')
 p=s['poland'];need(p['country']=='poland' and type(p['bytes']) is int and p['bytes']>0 and re.fullmatch('[a-f0-9]{64}',p['sha256']) is not None,'country input identity')
 b=p['header']['boxes'];need(len(b)==1 and len(b[0])==4 and b[0][0]<14.1 and b[0][1]<49.1 and b[0][2]>24.0 and b[0][3]>55.0,'national bbox missing')
 need(re.fullmatch(r'geofabrik-\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00',s['osm_release']) is not None and s['osm_release']=='geofabrik-'+p['replication_timestamp'] and s['snapshot_date']==p['replication_timestamp'][:10],'OSM timestamp identity')
 path=s['pbf_path'];need((re.fullmatch(r'/(?:var/tmp|mnt)/[A-Za-z0-9._/-]+\.pbf',path) is not None or pbf_root_ok(path)) and '..' not in path,'unsafe PBF path')
 need(re.fullmatch(r'\d{4}-\d{2}-\d{2}\.\d+',s['overture_release']) is not None and s['overture_bbox']==PINS['overture_bbox'],'Overture release/bbox')
 need(s['coverage']==PINS['coverage'] and s['tzif_sha256']==PINS['tzif_sha256'],'frozen TZIF/coverage; separate contract renewal required')
 return s
if __name__=='__main__':
 s=read_spec(sys.argv[1]);p=s['poland'];v={'PBF':s['pbf_path'],'PBF_SHA':p['sha256'],'PBF_BYTES':p['bytes'],'BBOX':','.join(map(str,s['overture_bbox'])),'RELEASE':s['overture_release'],'OSM_RELEASE':s['osm_release']}
 print('\n'.join(f'{k}={shlex.quote(str(x))}' for k,x in v.items()))
