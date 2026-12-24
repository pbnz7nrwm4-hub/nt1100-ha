#!/usr/bin/env python3
"""Additional archive checks; never authorizes publication or activation."""
import collections, gzip, hashlib, json, struct, zipfile
from pathlib import Path


def inspect_pmtiles(f, size):
    h=f.read(127)
    if len(h)!=127 or h[:8]!=b'PMTiles\x03':raise ValueError('invalid PMTiles header')
    root,rl,meta,ml,leaf,ll,tile,tl,addressed,entries,contents=struct.unpack_from('<11Q',h,8)
    if not (127<=root and rl>0 and root+rl<=meta and ml>0 and meta+ml<=leaf and leaf+ll<=tile and tl>0 and tile+tl<=size and 0<contents<=entries<=addressed):raise ValueError('invalid PMTiles ranges/counts')
    if not (h[100]<=h[101]<=30):raise ValueError('invalid PMTiles zooms')
    # Header's metadata compression: 1 none, 2 gzip. No unbounded decompression.
    if ml>16*1024*1024:raise ValueError('PMTiles metadata budget')
    f.seek(meta);raw=f.read(ml)
    if h[97]==2:
        import io
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as g:raw=g.read(16*1024*1024+1)
    elif h[97]!=1:raise ValueError('unsupported PMTiles metadata compression')
    if len(raw)>16*1024*1024:raise ValueError('PMTiles metadata expansion budget')
    d=json.loads(raw); layers={x['id']:x for x in d.get('vector_layers',[])}
    if not {'roads','poi'}<=layers.keys():raise ValueError('PMTiles metadata missing road/POI layers')
    return {'addressed_tiles':addressed,'tile_entries':entries,'tile_contents':contents,'zoom':[h[100],h[101]],'layers':sorted(layers),'road_fields':sorted(layers['roads'].get('fields',{}))}


def decode_ntap(data):
    if len(data)<10 or data[:4]!=b'NTAP' or data[4]!=1:raise ValueError('invalid NTAP header')
    count=struct.unpack_from('<I',data,6)[0]; i=10; rows=[]
    for _ in range(count):
        names=[]
        for k in range(3):
            if i>=len(data):raise ValueError('NTAP truncated string length')
            n=data[i];i+=1
            if i+n>len(data):raise ValueError('NTAP truncated string')
            names.append(data[i:i+n].decode('utf-8'));i+=n
        if i+9>len(data):raise ValueError('NTAP truncated entry')
        cid,lat,lon=struct.unpack_from('<Bii',data,i);i+=9
        if not -90000000<=lat<=90000000 or not -180000000<=lon<=180000000:raise ValueError('NTAP invalid coordinates')
        rows.append((names[1],cid,lat,lon))
    if i!=len(data):raise ValueError('NTAP trailing data')
    return rows


GRAPH_HEAD=struct.Struct('<4sBBhhIIII')
NODE_REC=struct.Struct('<iiII')
EDGE_REC=struct.Struct('<bbIHBBBBBBIHH')
RESTR_REC=struct.Struct('<IIIB')


def inspect_graph(z):
    cells={}; total=collections.Counter(); edges_to=[]
    for name in sorted(z.namelist()):
        if not (name.startswith('core/g_') and name.endswith('.ntg')):continue
        raw=z.read(name)
        if len(raw)<GRAPH_HEAD.size:raise ValueError('truncated graph')
        magic,fmt,flags,y,x,n,main,minor,r=GRAPH_HEAD.unpack_from(raw)
        if magic!=b'NTG1' or fmt!=1 or name!=f'core/g_{y}_{x}.ntg':raise ValueError('graph header/cell mismatch')
        if len(raw)!=GRAPH_HEAD.size+n*NODE_REC.size+(main+minor)*EDGE_REC.size+r*RESTR_REC.size:raise ValueError('graph length/count mismatch')
        cells[(y,x)]=n; prev_m=prev_b=0
        pos=GRAPH_HEAD.size
        for i in range(n):
            lat,lon,m,b=NODE_REC.unpack_from(raw,pos);pos+=NODE_REC.size
            if lat//100000!=y or lon//100000!=x or not prev_m<=m<=main or not prev_b<=b<=minor or (i==0 and (m or b)):raise ValueError('graph node offsets or coordinates invalid')
            prev_m,prev_b=m,b
        for _ in range(main+minor):
            dy,dx,target,length,speed,cls,fl,surf,prio,curv,wid,i0,i1=EDGE_REC.unpack_from(raw,pos);pos+=EDGE_REC.size
            if not (0<length and 5<=speed<=140 and 1<=cls<=15 and surf in (0,1,2) and 1<=prio<=100 and curv<=250 and i0!=i1):raise ValueError('invalid native graph edge')
            edges_to.append(((y+dy,x+dx),target));total['surface_'+str(surf)]+=1
        for _ in range(r):
            via,fr,to,kind=RESTR_REC.unpack_from(raw,pos);pos+=RESTR_REC.size
            if via>=n or kind not in (1,2):raise ValueError('invalid native graph restriction')
        total.update(nodes=n,edges=main+minor,restrictions=r,cells=1)
    if not cells or not total['edges']:raise ValueError('empty graph')
    if any(key not in cells or target>=cells[key] for key,target in edges_to):raise ValueError('native graph edge target missing')
    return dict(total)


def inspect(path,sidecar,snapshot,beta=True):
    p=Path(path); evidence=json.loads(Path(sidecar).read_text()); snap=json.loads(Path(snapshot).read_text())
    from poi_engine import sha256_file
    if evidence['package']['sha256']!=sha256_file(p) or evidence['publication_authorized'] is not False:raise ValueError('candidate digest/publication mismatch')
    with zipfile.ZipFile(p) as z:
        if z.testzip():raise ValueError('ZIP CRC failure')
        with z.open('map.pmtiles') as f:pm=inspect_pmtiles(f,z.getinfo('map.pmtiles').file_size)
        if beta and not {'tunnel_kind','bridge_kind','surface_kind'}<=set(pm['road_fields']):raise ValueError('beta road metadata missing')
        rows=decode_ntap(z.read('core/a_poi.nta'))
        canon={(r['category_id'],round(r['lat']*1e6),round(r['lon']*1e6)) for r in snap['records']}
        if any((cid,lat,lon) not in canon for _,cid,lat,lon in rows):raise ValueError('NTAP inconsistent with snapshot')
        styles={n:json.loads(z.read('style-'+n+'.json')) for n in ('moto-day','moto-night','car-day','car-night')}
        if beta and (styles['moto-day']==styles['car-day'] or styles['moto-night']==styles['car-night']):raise ValueError('moto/car styles not distinct')
        if z.read('style.json')!=z.read('style-moto-day.json'):raise ValueError('default style mismatch')
        pois=json.loads(z.read('poi.json'));counts=collections.Counter(r['category_id'] for r in snap['records'])
        return {'pmtiles':pm,'graph':inspect_graph(z),'ntap_rows':len(rows),'poi_json_rows':len(pois),'canonical_categories':dict(counts),'style_counts':{k:len(v['layers']) for k,v in styles.items()},'publication_authorized':False}


def compare(a,b):
    a,b=(json.loads(Path(x).read_text()) for x in (a,b))
    graph_keys=lambda d:{k:v for k,v in d['files'].items() if k.startswith('core/g_') or k.endswith('.nto')}
    result={'same_graph_generation':a['graph_generation_id']==b['graph_generation_id'],'same_graph_bytes':graph_keys(a)==graph_keys(b),'same_cartography_generation':a['cartography_generation_id']==b['cartography_generation_id'],'changed_poi_generation':a['poi_generation_id']!=b['poi_generation_id'],'changed_package':a['package']['sha256']!=b['package']['sha256']}
    if not all(result.values()):raise ValueError('generation separation failed: '+str(result))
    return result
