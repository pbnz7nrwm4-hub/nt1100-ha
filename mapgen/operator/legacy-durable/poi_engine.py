#!/usr/bin/env python3
"""APEX POI candidate preparation. No networking, activation or graph building.
Inputs: local Overture GeoJSON/GeoJSONSeq; OSM diagnostic JSON or osmium PBF.
All coordinates are WGS84. Publication is intentionally outside this module.
"""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unicodedata
import uuid

POLICY = 'map-d01-candidate-v3-beta'
NAMESPACE = uuid.UUID('cddf9f11-2b64-4e31-b922-9a7ba6ef5115')
# Existing category IDs in build_map.py. No new IDs.
OSM_TAGS = {
    'amenity': {'fuel':10,'restaurant':11,'fast_food':11,'pub':11,'bar':11,'ice_cream':11,'cafe':12,'charging_station':16,'parking':19,'toilets':20,'drinking_water':21,'pharmacy':22,'hospital':23,'atm':24,'townhall':26,'post_office':27,'bank':28,'police':29,'courthouse':30},
    'tourism': {'viewpoint':13,'hotel':15,'guest_house':15,'motel':15,'picnic_site':18,'camp_site':25},
    'mountain_pass': {'yes':14}, 'natural':{'saddle':14}, 'shop':{'motorcycle':17,'motorcycle_repair':17}, 'office':{'government':26},
}
OV_TAGS = {
    'gas_station':(10,'fuel'),'fueling_station':(10,'fuel'),'truck_gas_station':(10,'fuel'),
    'restaurant':(11,'restaurant'),'fast_food_restaurant':(11,'fast_food'),'bar':(11,'bar'),'pub':(11,'pub'),'ice_cream_shop':(11,'ice_cream'),
    'coffee_shop':(12,'cafe'),'cafe':(12,'cafe'), 'hotel':(15,'hotel'),'motel':(15,'motel'),'guest_house':(15,'guest_house'),
    'ev_charging_station':(16,'charging_station'),'motorcycle_dealer':(17,'motorcycle'),'motorcycle_repair':(17,'motorcycle_repair'),
    'pharmacy':(22,'pharmacy'),'hospital':(23,'hospital'),'atm':(24,'atm'),'campground':(25,'camp_site'),'camp_site':(25,'camp_site'),
    'post_office':(27,'post_office'),'bank_or_credit_union':(28,'bank'),'bank':(28,'bank'),'credit_union':(28,'bank'),
}
# 25.12: prostokat Polski obejmuje kawal Czech, Niemiec, Slowacji, Ukrainy i Litwy. Mapa i drogi sa tylko z Polski, a zagraniczne miejsca
# (ok. 84 tys.) wypychaly z poi.json polskie bankomaty i parkingi. Miejsce bez kraju w danych zostaje.
OV_COUNTRIES = {'PL'}
# Kategorie Overture bywaja bledne: „szpital” to czesto przychodnia albo gabinet, „apteka” drogeria lub zielarnia. Wpis z samego Overture
# musi to potwierdzic nazwa; miejsca z OSM (amenity=hospital/pharmacy) zostaja bez zmian.
RE_HOSPITAL = re.compile(r'szpital|hospital')
RE_NOT_PHARMACY = re.compile(r'drogeri|rossmann|hebe|ziel|sklep|kosmety|natura|suplement|weteryn|izba')
PRIMARY_OV = {11,12,15,24,27,28}
UNION = {10,16,17,22,23,25}
OSM_ONLY = {13,14,18,19,20,21,26,29,30}
CATEGORIES = PRIMARY_OV | UNION | OSM_ONLY
STATUS = {'open','temporarily_closed','permanently_closed','unknown'}
ACCESS = {'public','restricted','private','prohibited','unknown'}
FEE = {'free','paid','conditional','unknown'}


def canonical(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')


def canonical_chunks(x):
    # Same canonical JSON encoding, no second whole-snapshot byte array.
    for chunk in json.JSONEncoder(sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).iterencode(x):
        yield chunk.encode('utf-8')


def canonical_digest(x):
    h=hashlib.sha256()
    for chunk in canonical_chunks(x): h.update(chunk)
    return h.hexdigest()


def sha256_file(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):
            h.update(chunk)
    return h.hexdigest()


def fold(s):
    s=unicodedata.normalize('NFKD',str(s or '').lower().replace('ł','l'))
    return ' '.join(re.findall(r'[a-z0-9]+',''.join(c for c in s if not unicodedata.combining(c))))


def txt(s):
    return s.strip() if isinstance(s,str) and s.strip() else None


def primary(obj):
    return txt(obj.get('primary')) if isinstance(obj,dict) else None


def coordinates(lat,lon):
    try:
        if isinstance(lat,bool) or isinstance(lon,bool): return None
        lat,lon=float(lat),float(lon)
        if math.isfinite(lat) and math.isfinite(lon) and -90<=lat<=90 and -180<=lon<=180:
            return lat,lon
    except (TypeError,ValueError,OverflowError): pass
    return None


def polygon_point(rings):
    """Point inside a polygon, accounting for holes, using horizontal scanlines."""
    if not rings or not rings[0]: return None
    try:
        ys=sorted({float(p[1]) for r in rings for p in r})
        if len(ys)<2: return None
        mids=[(a+b)/2 for a,b in zip(ys,ys[1:]) if b>a]
        mid=(ys[0]+ys[-1])/2
        for y in sorted(mids,key=lambda v:abs(v-mid))[:32]:
            xs=[]
            for ring in rings:
                for a,b in zip(ring,ring[1:]+ring[:1]):
                    if (a[1]>y)!=(b[1]>y): xs.append(a[0]+(b[0]-a[0])*(y-a[1])/(b[1]-a[1]))
            xs.sort()
            if len(xs)%2: continue
            spans=[(b-a,a,b) for a,b in zip(xs[::2],xs[1::2]) if b>a]
            if spans:
                _,a,b=max(spans)
                return coordinates(y,(a+b)/2)
    except (ValueError,TypeError,IndexError,OverflowError): pass
    return None


def line_point(points):
    """Length-weighted point on the source line (local WGS84 geometry).

    This is a representative POI position, not a verified entrance/routing snap.
    Reject malformed or zero-length geometry instead of fabricating coordinates.
    """
    if not isinstance(points, (list, tuple)) or len(points)<2: return None
    pts=[]
    for p in points:
        if not isinstance(p,(list,tuple)) or len(p)<2: return None
        pt=coordinates(p[1],p[0])
        if pt is None: return None
        pts.append(pt)
    segments=[]
    for (a,b),(c,d) in zip(pts,pts[1:]):
        # The candidate is in central Europe. Reject an unhandled dateline crossing.
        if abs(d-b)>180: return None
        length=math.hypot(c-a,(d-b)*math.cos(math.radians((a+c)/2)))
        if length>0: segments.append((a,b,c,d,length))
    if not segments: return None
    remaining=sum(seg[4] for seg in segments)/2
    for a,b,c,d,length in segments:
        if remaining<=length:
            t=remaining/length
            return coordinates(a+(c-a)*t,b+(d-b)*t)
        remaining-=length
    return pts[-1]


def geom_point(g, allow_line=False):
    if not isinstance(g,dict): return None
    c=g.get('coordinates'); k=g.get('type')
    try:
        if k=='Point': return coordinates(c[1],c[0])
        if k=='LineString' and allow_line: return line_point(c)
        if k=='Polygon': return polygon_point(c)
        if k=='MultiPolygon':
            for p in sorted(c,key=lambda x:len(x[0]) if x else 0,reverse=True):
                point=polygon_point(p)
                if point: return point
    except (TypeError,ValueError,IndexError,OverflowError): pass
    return None


def osm_original_id(fid):
    """Osmium type_id: a(2*way id) / a(2*relation id+1) are not OSM IDs.
    Normalize to n/w/r so a way's identity does not depend on export geometry.
    """
    if not isinstance(fid,str) or not re.fullmatch(r'[nwar][0-9]+',fid): return None
    number=int(fid[1:]); kind=fid[0]
    if kind=='a': kind,number=('r' if number%2 else 'w'),number//2
    return kind+str(number) if number>0 else None


def osm_geometry_rank(f):
    geom=f.get('geometry') or {}
    return {'Polygon':3,'MultiPolygon':3,'LineString':2,'Point':1}.get(geom.get('type'),0) if isinstance(geom,dict) else 0


def read_features(path):
    # GeoJSONSeq for large extracts; regular JSON only for bounded local samples.
    with open(path,encoding='utf-8') as f:
        if str(path).lower().endswith(('.jsonl','.geojsonseq','.ndjson')):
            for line in f:
                line=line.strip().lstrip('\x1e')
                if line: yield json.loads(line)
        else:
            if Path(path).stat().st_size>128*1024*1024:
                raise ValueError('JSON >128 MiB: use GeoJSONSeq')
            data=json.load(f)
            if isinstance(data,dict) and data.get('type')=='FeatureCollection': data=data['features']
            if not isinstance(data,list): raise ValueError('expected FeatureCollection or array')
            yield from data


def bbox_contains(bbox,lat,lon):
    w,s,e,n=bbox
    return w<=lon<=e and s<=lat<=n


def bbox_value(s):
    b=tuple(map(float,s.split(',')))
    if len(b)!=4 or not all(math.isfinite(x) for x in b) or not(-180<=b[0]<b[2]<=180 and -90<=b[1]<b[3]<=90):
        raise ValueError('bbox W,S,E,N invalid')
    return b


def pbf_header_bbox(info):
    """Normalize flat and nested Osmium JSON boxes; fail closed on missing/invalid bounds."""
    boxes=info.get('header',{}).get('boxes')
    if not isinstance(boxes,list) or not boxes:
        raise ValueError('PBF missing valid header bounding box; extract with --set-bounds')
    normalized=[]
    for box in boxes:
        if isinstance(box,list) and len(box)==2 and all(isinstance(pt,list) and len(pt)==2 for pt in box):
            box=box[0]+box[1]
        if not isinstance(box,list) or len(box)!=4 or any(type(x) not in (int,float) for x in box):
            raise ValueError('PBF invalid header bounding box representation')
        normalized.append(bbox_value(','.join(map(str,box))))
    return (min(b[0] for b in normalized),min(b[1] for b in normalized),max(b[2] for b in normalized),max(b[3] for b in normalized))


def osm_category(t):
    for key,vals in OSM_TAGS.items():
        value=t.get(key)
        if value in vals: return vals[value],value
    return None


def overture_category(p):
    tax=p.get('taxonomy') or {}
    primary_cat=tax.get('primary')
    # Prefer the most specific taxonomy. Drugstore is not necessarily a pharmacy.
    if primary_cat in {'drugstore','package_locker','parcel_locker','courier_and_delivery_service'}: return None
    if primary_cat in OV_TAGS: return OV_TAGS[primary_cat]
    for cat in reversed(tax.get('hierarchy') or []):
        if cat in OV_TAGS: return OV_TAGS[cat]
    # Broad "pharmacy_and_drug_store" intentionally not mapped.
    return OV_TAGS.get(p.get('basic_category'))


def osm_record(f,release,stats):
    if f.get('type')=='Feature':
        t=f.get('properties') or {}; fid=f.get('id'); pt=geom_point(f.get('geometry'),allow_line=True)
    else:
        t=f.get('tags') or {}; rawid=f.get('id'); fid={'node':'n','way':'w','relation':'r'}.get(f.get('type'),'')+str(rawid) if rawid is not None else None
        pt=coordinates(f.get('lat'),f.get('lon'))
    category=osm_category(t)
    if not category: return None
    if not pt:
        stats['osm_missing_geometry']+=1; return None
    fid=osm_original_id(fid)
    if fid is None:
        stats['osm_missing_id']+=1; return None
    if osm_geometry_rank(f)==2: stats['osm_valid_linestring']+=1
    cid,sub=category; lat,lon=pt
    if t.get('disused')=='yes' or t.get('abandoned')=='yes' or t.get('operating_status')=='permanently_closed': status='permanently_closed'
    else: status='unknown'
    access={'yes':'public','public':'public','permissive':'restricted','customers':'restricted','destination':'restricted','private':'private','no':'prohibited'}.get(t.get('access'),'unknown')
    fee={'yes':'paid','no':'free','conditional':'conditional'}.get(t.get('fee'),'unknown')
    street=txt(t.get('addr:street') or t.get('addr:place')); number=txt(t.get('addr:housenumber'))
    address=' '.join(x for x in (street,number) if x) or None
    return dict(key='osm:'+fid,source='osm',category_id=cid,subtype=sub,name=txt(t.get('name') or t.get('brand') or t.get('operator')),brand=txt(t.get('brand') or t.get('operator')),lat=lat,lon=lon,address=address,city=txt(t.get('addr:city')),status=status,observed_at=None,confidence=None,access=access,fee=fee,restrictions={k:t[k] for k in ('access:conditional','motor_vehicle','motorcycle','motorcar','opening_hours','fee:conditional') if k in t} or None,provenance=[{'source':'osm','record_id':fid,'dataset':'OpenStreetMap','release':release,'license':'ODbL-1.0','updated_at':None}])


def overture_id(f):
    """Support both GeoJSON Feature.id and older properties.id exports.

    Conflicting nonempty IDs are invalid; never silently choose one.
    """
    top=txt(f.get('id')); legacy=txt((f.get('properties') or {}).get('id'))
    if top and legacy and top!=legacy: return None
    return top or legacy


def overture_record(f,release,stats):
    p=f.get('properties') or {}; category=overture_category(p)
    if not category: return None
    pt=geom_point(f.get('geometry'))
    if not pt: stats['overture_missing_geometry']+=1; return None
    fid=overture_id(f)
    if not fid: stats['overture_missing_id']+=1; return None
    cid,sub=category; name=primary(p.get('names')); brand=primary((p.get('brand') or {}).get('names'))
    if cid==10 and re.search(r'\b(paczka|paczkomat|parcel|paketshop|packstation|locker)\b',fold(name)):
        stats['fuel_category_mismatch']+=1; return None
    if cid==10 and fuel_not_station({'name':name}): stats['fuel_category_mismatch']+=1; return None
    addr=(p.get('addresses') or [{}])[0] or {}; lat,lon=pt
    if addr.get('country') and addr['country'] not in OV_COUNTRIES: stats['overture_foreign']+=1; return None
    label=fold(name or brand)
    if (cid==23 and not RE_HOSPITAL.search(label)) or (cid==22 and RE_NOT_PHARMACY.search(label) and 'aptek' not in label):
        stats['overture_category_mismatch']+=1; return None
    provenance=[]
    for s in p.get('sources') or []:
        if not isinstance(s,dict): continue
        provenance.append({'source':'overture','record_id':s.get('record_id'),'dataset':s.get('dataset'),'provider':s.get('provider'),'resource':s.get('resource'),'release':release,'license':s.get('license'),'updated_at':s.get('update_time'),'property':s.get('property')})
    # Do not silently drop records with unknown license; candidate reports them.
    if not provenance or any(not x['license'] for x in provenance): stats['overture_license_unknown']+=1
    status=p.get('operating_status') if p.get('operating_status') in STATUS else 'unknown'
    confidence=p.get('confidence')
    if type(confidence) not in (int,float) or not math.isfinite(confidence) or not 0<=confidence<=1: confidence=None
    # Source modification timestamp is not an observation of business operation.
    return dict(key='overture:'+fid,source='overture',category_id=cid,subtype=sub,name=name or brand,brand=brand,lat=lat,lon=lon,address=txt(addr.get('freeform')),city=txt(addr.get('locality')),status=status,observed_at=None,confidence=confidence,access='unknown',fee='unknown',restrictions=None,provenance=provenance)


def distance(a,b):
    # Local distance for short POI matches; no routing or road snapping.
    la=math.radians((a['lat']+b['lat'])/2)
    return math.hypot((a['lat']-b['lat'])*111195, (a['lon']-b['lon'])*111195*math.cos(la))


def address_key(r):
    # House suffix and word order preserved semantically (3A vs 3B).
    a=fold(r.get('address')); c=fold(r.get('city'))
    return tuple(sorted(t for t in a.split() if t not in {'ul','ulica'})),c


def has_house(tokens):
    return any(re.fullmatch(r'\d+[a-z]?',t) for t in tokens)


def conflicting_address(a,b):
    if same_address(a,b): return False      # "al. marsz. J. Pilsudskiego 85" = "aleja Marszalka Jozefa Pilsudskiego 85"
    aa,ac=address_key(a); ba,bc=address_key(b)
    return bool(aa and ba and ((aa!=ba and has_house(aa) and has_house(ba)) or (ac and bc and ac!=bc)))


def fuel_name(r):
    name=fold(r.get('brand') or r.get('name'))
    return ' '.join(x for x in name.split() if x not in {'stacja','paliw','station','gas','fuel','petrol','benzynowa'} and not x.isdigit())


def station_number(r):
    m=re.match(r'^\s*(\d{3,8})\s+',r.get('name') or '')
    return m.group(1).lstrip('0') or '0' if m else None


def same_entity(a,b):
    if a['category_id']!=b['category_id'] or conflicting_address(a,b): return False
    d=distance(a,b)
    if a['category_id']==10:
        na,nb=station_number(a),station_number(b)
        if na and nb and na!=nb: return False
        aa,ac=address_key(a); ba,bc=address_key(b)
        # Stronger address match permits forecourt-sized separation, not generic proximity.
        fa,fb=fold(a.get('brand')),fold(b.get('brand'))
        if fa and fa==fb and aa and aa==ba and has_house(aa) and ac and ac==bc and d<=80: return True
    an,bn=fold(a.get('name')),fold(b.get('name'))
    if an and an==bn and a['category_id']!=10:
        if d<=60 and same_address(a,b): return True
        if d<=10 and a['category_id']==24: return True      # kilka bankomatow jednej sieci w jednym miejscu = jeden wpis
    if d>30: return False
    if an and an==bn and an not in {'atm','bankomat','parking','apteka','pharmacy','stacja paliw','gas station','restaurant','restauracja','hotel','toaleta','woda pitna','punkt widokowy'}:
        if a.get('brand') and b.get('brand') and fold(a['brand'])!=fold(b['brand']): return False
        return True
    if a['category_id']==10:
        fa,fb=fuel_name(a),fuel_name(b)
        aa,ac=address_key(a); ba,bc=address_key(b)
        if fa and fa==fb and d<=15: return True
        if fa and fb and aa and aa==ba and d<=15 and (fa in fb.split() or fb in fa.split()): return True
        if a.get('brand') and b.get('brand') and fold(a['brand'])==fold(b['brand']) and d<=15: return True
    return False


def bucket(r):
    return math.floor(r['lat']*1000),math.floor(r['lon']*1000),r['category_id']


def nearby(grid,r):
    y,x,c=bucket(r)
    # Poland/central Europe only for this candidate; no polar/dateline use.
    for dy in range(-2,3):
        for dx in range(-2,3): yield from grid.get((y+dy,x+dx,c),())


def quality_order(r):
    # Unknown confidence is not treated as closed. Never prioritize freshness as status.
    return (0 if r['source']=='overture' else 1,0 if r.get('brand') else 1,0 if r.get('address') else 1,0 if r.get('name') else 1,-(r['confidence'] if r['confidence'] is not None else -1),r['key'])


def providers(members):
    return {str(p.get('provider') or p.get('dataset')).lower() for r in members for p in r['provenance'] if p.get('source')=='overture' and p.get('property') in ('',None) and (p.get('provider') or p.get('dataset')) and str(p.get('provider') or p.get('dataset')).lower()!='overture'}


def provider_dates(members):
    out={}
    for r in members:
        for p in r['provenance']:
            k=str(p.get('provider') or p.get('dataset')).lower(); d=p.get('updated_at')
            if p.get('source')=='overture' and p.get('property') in ('',None) and k!='overture' and isinstance(d,str): out[k]=max(out.get(k,''),d)
    return out


# --- Stacje paliw: marka i "jeden plac = jeden wpis" (24.12.2026, zgloszenie Adriana: Bliska przy ORLEN-ie, Bierun, Oswiecimska 422).
# (slowa w nazwie po fold(), etykieta). Kolejnosc ma znaczenie: pierwsza pasujaca wygrywa.
FUEL_BRANDS=(('circle k','Circle K'),('as 24','AS 24'),('as24','AS 24'),('slovnaft','Slovnaft'),('orlen','ORLEN'),('shell','Shell'),
    ('moya','MOYA'),('mol','MOL'),('bp','bp'),('amic','AMIC'),('avia','AVIA'),('pieprzyk','Pieprzyk'),('watis','Watis'),('huzar','Huzar'),
    ('totalenergies','TotalEnergies'),('auchan','Auchan'),('carrefour','Carrefour'),('intermarche','Intermarché'),('leclerc','E.Leclerc'),
    ('eurowag','Eurowag'),('ids','IDS'),('lotos','LOTOS'),('bliska','Bliska'),('lukoil','Lukoil'),('statoil','Statoil'),('neste','Neste'),
    ('benzina','Benzina'))
# Marki wycofane z rynku: przegrywaja z kazda obecna marka na tym samym placu. Bliska -> ORLEN (2015), Benzina -> ORLEN (2023),
# LOTOS -> ORLEN/MOL (2022-2025), Statoil -> Circle K, Lukoil -> AMIC, Neste -> Shell.
FUEL_RETIRED={'Bliska','Benzina','LOTOS','Statoil','Lukoil','Neste'}
# Karty flotowe: dystrybutor na cudzej stacji, nie szyld stacji.
FUEL_CARD={'AS 24','IDS','Eurowag'}
# Szyldy, ktorych od lat nie ma: bez obecnej marki obok zostaje sama "Stacja paliw", nie dawna nazwa.
FUEL_GONE={'Bliska','Benzina','Statoil','Lukoil','Neste'}
FUEL_FAR_M=3000     # ten sam adres i miejscowosc: jedna stacja mimo blednego geokodowania w jednym ze zrodel
FUEL_PROVIDER_WEIGHT={'uberall':2.5,'dac':2.5,'pinmeto':2.5,'alltheplaces':1.5,'microsoft':1.0,'meta':1.0,'foursquare':0.5}
STREET_NOISE={'ul','ulica','al','aleja','aleje','os','osiedle','pl','plac','gen','generala','ks','sw','im','nr','dk','dw'}


def fuel_brand(r):
    """Etykieta marki z pola brand, a bez niej z nazwy; None = stacja bez znanej sieci."""
    for text in (r.get('brand'),r.get('name')):
        words=' '+fold(text)+' '
        for key,label in FUEL_BRANDS:
            if ' '+key+' ' in words: return label
    return None


def fuel_not_station(r):
    """Ladowarki i paczkomaty opisane w zrodle jako stacja paliw."""
    return bool(re.search(r'\b(ladowania|ladowarka|charging|charger|paczka|paczkomat)\b',fold(r.get('name'))))


def official_number(r):
    """Numer stacji z wlasnego spisu sieci: "0321 ORLEN - Bierun", "MOYA Bierun (920)"."""
    return station_number(r) or next(iter(re.findall(r'\((\d{2,5})\)\s*$',r.get('name') or '')),None)


def split_address(r):
    text=fold(re.sub(r'\b\d{2}-\d{3}\b.*','',r.get('address') or ''))     # kod pocztowy i to, co po nim
    text=re.sub(r'\b(\d+) ([a-z])\b',r'\1\2',text)                      # "75 a" = "75A"
    tokens=[t for t in text.split() if t not in STREET_NOISE]
    house={t for t in tokens if re.fullmatch(r'\d+[a-z]?',t)}
    return {t for t in tokens if t not in house and len(t)>1},house


def same_address(a,b,letters=True):
    """Ten sam numer i ulica; imie patrona moze byc tylko w jednym zrodle (Kasprzaka 84 = Marcina Kasprzaka 84).
    letters=False: litera przy numerze nie rozroznia (31 = 31A)."""
    (sa,ha),(sb,hb)=split_address(a),split_address(b)
    if not letters: ha,hb=({t.rstrip('abcdefghijklmnopqrstuvwxyz') for t in x} for x in (ha,hb))
    return bool(ha and ha==hb and sa and sb and (sa<=sb or sb<=sa))


def different_address(a,b):
    (sa,ha),(sb,hb)=split_address(a),split_address(b)
    return bool(ha and hb and sa and sb and not same_address(a,b))


def site_address(r):
    """Klucz (numer, miejscowosc) do szukania tej samej stacji zle umieszczonej na mapie; None bez pelnego adresu."""
    street,house=split_address(r); city=fold(r.get('city'))
    return (tuple(sorted(house)),city) if street and house and city else None


def same_fuel_site(g,h):
    """Czy dwie grupy rekordow to jeden plac stacji. Blizniacze stacje po obu stronach drogi (inny numer, > 60 m) zostaja osobno."""
    a,b=g[0],h[0]; d=distance(a,b)
    if d>100 and not (d<=FUEL_FAR_M and any(site_address(m)==site_address(n)!=None and same_address(m,n) for m in g for n in h)): return False
    fa,fb=fuel_brand(a),fuel_brand(b)
    numbers=[{official_number(m) for m in x}-{None} for x in (g,h)]
    if fa==fb and all(numbers) and not numbers[0]&numbers[1]: return False
    if any(same_address(m,n) for m in g for n in h): return True
    if d<=20: return True
    if d>60: return False
    if any(same_address(m,n,letters=False) for m in g for n in h): return True
    if (fa in FUEL_RETIRED)!=(fb in FUEL_RETIRED) and fa and fb: return True
    if any(different_address(m,n) for m in g for n in h): return False
    return fa==fb and fa is not None or (d<=40 and not (fa and fb))


def fuel_weight(r):
    """Waga wpisu jako dowodu marki. Zmierzone na Overture 2026-12-16 (Polska, 12,5 tys. wpisow):
    - AllThePlaces zbiera spisy sieci ("0321 ORLEN - Bierun", "MOYA Bierun (920)", MOL "MIASTO , ULICA") i spis akceptanta kart
      ("Bliska", "Orlen", "MOYA Station": sama marka, miasto bez polskich liter), ktory trzyma dawne szyldy;
    - strony Meta "ORLEN Art & Science" / "Emocje do pelna" to przemianowane strony LOTOS-u, takze stacji oddanych MOL-owi."""
    if r['source']=='osm': return 2.0
    if 'art science' in fold(r.get('brand')): return 0.3
    weight=max([FUEL_PROVIDER_WEIGHT.get(p,0.5) for p in providers([r])] or [0.5])
    if 'alltheplaces' in providers([r]):
        bare=re.sub(r'\b(station|stacja|paliw)\b','',fold(r.get('name'))).strip() in {k for k,_ in FUEL_BRANDS}
        weight=0.7 if bare else 2.5
    return weight+(1 if official_number(r) else 0)


def fuel_votes(g):
    """Glos grupy na marke: suma wag wpisow; najwiecej waza wlasne spisy sieci i OSM."""
    out=Counter()
    for r in g:
        label=fuel_brand(r)
        if not label: continue
        out[label]+=fuel_weight(r)
    return out


def fuel_winner(votes):
    if not votes: return None
    return min(votes,key=lambda b:(b in FUEL_RETIRED,b in FUEL_CARD,-votes[b],b))


def fuel_sites(groups,grid,skip=()):
    """{indeks zostajacej grupy: ([indeksy wchlonietych], marka)}. Bez lancuchow: kazdy plac ma jedna kotwice."""
    def strength(i):
        g=groups[i]; v=fuel_votes(g); best=fuel_winner(v)
        return (best is None,best in FUEL_RETIRED or best in FUEL_CARD,-(v[best] if best else 0),quality_order(g[0]))
    order=sorted((i for i,g in enumerate(groups) if g[0]['category_id']==10 and i not in skip),key=strength)
    taken=set(); out={}; addresses=defaultdict(list)
    for i in order:
        for key in {site_address(m) for m in groups[i]}-{None}: addresses[key].append(i)
    for i in order:
        if i in taken: continue
        far=[j for key in sorted({site_address(m) for m in groups[i]}-{None}) for j in addresses[key]]
        near=[j for j in dict.fromkeys([*nearby(grid,groups[i][0]),*far]) if j!=i and j not in taken and j not in skip and same_fuel_site(groups[i],groups[j])]
        if not near: continue
        taken.update([i]+near); members=[i]+near
        votes=sum((fuel_votes(groups[j]) for j in members),Counter()); brand=fuel_winner(votes)
        keep=next((j for j in sorted(members,key=strength) if fuel_brand(groups[j][0])==brand),i)
        out[keep]=([j for j in members if j!=keep],brand)
    return out


def fuel_label(groups,idx,sites):
    if idx in sites: return sites[idx][1]
    return fuel_winner(fuel_votes(groups[idx]))


def merge_records(records,previous_registry=None):
    registry=dict(previous_registry or {}); stats=Counter(); groups=[]; grid=defaultdict(list); seen={}; decisions=[]
    for r in records:
        if r['key'] in seen and canonical(r)!=canonical(seen[r['key']]): raise ValueError('conflicting duplicate source key: '+r['key'])
        seen[r['key']]=r
    for r in sorted(seen.values(),key=quality_order):
        candidates=[]
        for idx in nearby(grid,r):
            g=groups[idx]
            old_ids={registry[k['key']] for k in g+[r] if k['key'] in registry}
            if len(old_ids)>1: continue
            if all(same_entity(r,m) for m in g): candidates.append(idx)
        if len(candidates)==1:
            groups[candidates[0]].append(r); stats['merged_records']+=1
        else:
            idx=len(groups); groups.append([r]); grid[bucket(r)].append(idx)
            if len(candidates)>1: stats['ambiguous_matches']+=1
    # Stronger fuel-site evidence can suppress a likely historical label. Not proof of closure;
    # never merge IDs of distinct brands. Require corroborating providers, complete address,
    # a shared provider's later update, <=15 m, and no competing explicit open status.
    suppressed={}
    for i,g in enumerate(groups):
        a=g[0]
        if a['category_id']!=10 or not a.get('address') or len(providers(g))<2: continue
        for j in nearby(grid,a):
            if i==j: continue
            h=groups[j]; b=h[0]
            if distance(a,b)>15 or len(providers(h))>1 or any(m.get('address') or m['status']=='open' for m in h): continue
            if not fuel_name(a) or not fuel_name(b) or fuel_name(a)==fuel_name(b): continue
            da,db=provider_dates(g),provider_dates(h)
            if any(da.get(k,'')>v for k,v in db.items()): suppressed[j]=i
    # Jedna fizyczna stacja = jeden wpis (24.12): kilka zrodel opisuje ten sam plac roznymi (czesto dawnymi) markami.
    sites=fuel_sites(groups,grid,suppressed)
    site_of={j:i for i,(js,_) in sites.items() for j in js}
    result=[]
    used_ids=set()
    for idx,g in enumerate(groups):
        a=g[0]; cid=a['category_id']; keys=[m['key'] for m in g]; sources={m['source'] for m in g}
        known={registry[k] for k in keys if k in registry}
        if len(known)>1: raise ValueError('identity conflict')
        entity=next(iter(known),str(uuid.uuid5(NAMESPACE,a['key'])))
        if entity in used_ids: raise ValueError('previous identity split requires review')
        used_ids.add(entity)
        for k in keys: registry[k]=entity
        statuses={m['status'] for m in g}-{'unknown'}
        conflict=[]
        if len(statuses)>1: status='unknown'; conflict.append('contradictory_operating_status')
        else: status=next(iter(statuses),'unknown')
        reason=None
        if idx in suppressed: reason='likely_historical_fuel_brand'
        elif idx in site_of: reason='fuel_same_site'
        elif status=='permanently_closed': reason='explicit_permanently_closed'
        elif cid in PRIMARY_OV and 'overture' not in sources: reason='policy_overture_primary'
        elif cid in OSM_ONLY and 'osm' not in sources: reason='policy_osm_primary'
        elif cid in UNION and 'overture' not in sources: stats['osm_fallback']+=1
        # No invented confirmation of access, fee or status. Do not copy stale brand from unrelated records.
        def known_value(field,unknown=None):
            values={m.get(field) for m in g if m.get(field) not in (None,unknown)}
            if len(values)>1: conflict.append('contradictory_'+field); return unknown
            return next(iter(values),unknown)
        if reason:
            stats[reason]+=1; decision={'poi_id':entity,'category_id':cid,'name':a['name'],'lat':a['lat'],'lon':a['lon'],'keys':keys,'reason':reason}
            if reason=='fuel_same_site': decision['kept_key']=groups[site_of[idx]][0]['key']
            decisions.append(decision)
            continue
        merged={k:a[k] for k in ('category_id','subtype','name','brand','lat','lon','address','city','confidence','observed_at')}
        merged.update(poi_id=entity,keys=keys,status=status,access=known_value('access','unknown'),fee=known_value('fee','unknown'),restrictions=a.get('restrictions'),provenance=[p for m in g for p in m['provenance']],conflict=conflict,primary_source=a['source'])
        if cid==10:
            label=fuel_label(groups,idx,sites)
            if label in FUEL_GONE: merged.update(name='Stacja paliw',brand=None); stats['fuel_gone_brand']+=1
            elif label: merged.update(name=label,brand=label)
            if not merged['address']:
                # Ten sam plac: adres od innego wpisu, gdy zwyciezca go nie ma.
                donor=next((m for j in [idx,*(sites.get(idx) or ((),None))[0]] for m in groups[j] if m.get('address')),None)
                if donor: merged.update(address=donor['address'],city=merged['city'] or donor['city'])
        result.append(merged)
    # poi.json ma klucz = wspolrzedne E6, wiec dwa miejsca w jednym punkcie (bankomat i bank, galeria) wypadaly z niego oba.
    # Od 24.12 kazde kolejne dostaje najblizsze wolne E6 (krok ok. 0,1 m, kolejnosc poi_id): nic nie ginie i nic sie nie laczy.
    used={}
    for r in sorted(result,key=lambda r:r['poi_id']):
        y,x=round(r['lat']*1e6),round(r['lon']*1e6); step=0
        while (y+step,x) in used: step+=1
        used[(y+step,x)]=1
        if step:
            stats['coordinate_offset']+=1; r['lat'],r['lon']=(y+step)/1e6,x/1e6
    return sorted(result,key=lambda r:r['poi_id']),registry,dict(stats),decisions


def prepare(osm_path,ov_path,bbox,osm_release,ov_release,pbf_sha=None,previous=None,max_records=500000,min_overture=1,diagnostics=None):
    stats=Counter(); rows=[]; representations={}; issue_counts=Counter(); examples=[]
    conflict_count=0
    for path,fn,release,label in ((osm_path,osm_record,osm_release,'osm'),(ov_path,overture_record,ov_release,'overture')):
        for f in read_features(path):
            stats[label+'_input']+=1
            before=(stats[label+'_missing_id'],stats[label+'_missing_geometry'])
            r=fn(f,release,stats)
            if not r:
                for index,reason in enumerate(('missing_id','missing_geometry')):
                    if stats[label+'_'+reason]<=before[index]: continue
                    props=f.get('properties') or f.get('tags') or {}
                    geom=f.get('geometry') or {}
                    shape=str(geom.get('type','unknown')) if isinstance(geom,dict) else 'invalid'
                    cat=osm_category(props) if label=='osm' else overture_category(props)
                    issue_counts[(label,reason,shape,str(cat[0] if cat else 'unknown'))]+=1
                    if len(examples)<30:
                        examples.append({'source':label,'reason':reason,'geometry_type':shape,'category_id':cat[0] if cat else None,'record_id':str(f.get('id') if label=='osm' else (f.get('id') or props.get('id')))[:120]})
                continue
            if label=='osm':
                # The default Osmium exporter can emit both area and line for one way.
                # Preserve one original OSM ID; prefer polygon over line. Compare all
                # non-geometric fields; conflicting source records still fail closed.
                rank=osm_geometry_rank(f); prior=representations.get(r['key'])
                if prior:
                    old,old_rank=prior
                    old_meta={k:v for k,v in old.items() if k not in ('lat','lon')}
                    new_meta={k:v for k,v in r.items() if k not in ('lat','lon')}
                    dual={rank,old_rank}=={2,3} and r['key'].startswith('osm:w')
                    if canonical(old_meta)!=canonical(new_meta) or (not dual and canonical(old)!=canonical(r)):
                        conflict_count+=1
                        issue_counts[('osm','conflicting_representation','mixed',str(r['category_id']))]+=1
                        if len(examples)<30: examples.append({'source':'osm','reason':'conflicting_representation','record_id':r['key'],'category_id':r['category_id']})
                        continue
                    stats['osm_duplicate_representation']+=1
                    if rank>old_rank: representations[r['key']]=(r,rank)
                else: representations[r['key']]=(r,rank)
            elif bbox_contains(bbox,r['lat'],r['lon']):
                rows.append(r);stats[label+'_mapped']+=1
            if len(rows)+len(representations)>max_records: raise ValueError('candidate record budget exceeded; partitioning required')
    for r,_ in representations.values():
        if bbox_contains(bbox,r['lat'],r['lon']): rows.append(r);stats['osm_mapped']+=1
    issues={'schema':1,'scope':'source_normalization_before_merge','stats':dict(stats),
            'issues':[{'source':key[0],'reason':key[1],'geometry_type':key[2],'category_id':key[3],'count':count} for key,count in sorted(issue_counts.items())],
            'examples':examples,'example_limit':30}
    if diagnostics: write_new(diagnostics,issues)
    if issue_counts: print('POI source issues: '+json.dumps(issues,ensure_ascii=False),flush=True)
    if conflict_count or (pbf_sha and any(stats[k] for k in ('osm_missing_id','osm_missing_geometry','overture_missing_id','overture_missing_geometry'))):
        raise ValueError('incomplete or conflicting source geometry/identity in PBF mode; see POI source issues / snapshot-diagnostics.json')
    if stats['overture_mapped']<min_overture: raise ValueError('Overture missing or too small; previous candidate must remain unchanged')
    if stats['osm_mapped']==0: raise ValueError('OSM input empty or incomplete')
    if previous and stats['overture_mapped'] < 0.5*previous.get('stats',{}).get('overture_mapped',0):
        raise ValueError('Overture count dropped >50%; previous snapshot remains untouched')
    registry=previous.get('registry',{}) if previous else {}
    if previous and tuple(previous['bbox'])!=tuple(bbox): raise ValueError('previous snapshot scope differs')
    entities,registry,counts,decisions=merge_records(rows,registry)
    if not entities: raise ValueError('empty canonical candidate')
    body={'schema':1,'policy':POLICY,'mode':'pbf_candidate' if pbf_sha else 'diagnostic','bbox':list(bbox),'sources':{'osm':{'release':osm_release,'sha256':sha256_file(osm_path),'pbf_sha256':pbf_sha},'overture':{'release':ov_release,'sha256':sha256_file(ov_path)}},'records':entities,'registry':registry,'stats':{**stats,**counts},'excluded':decisions}
    body['poi_generation_id']=canonical_digest(body)
    return body


def read_snapshot(path):
    with open(path,encoding='utf-8') as f: d=json.load(f)
    if not isinstance(d,dict) or d.get('schema')!=1 or d.get('policy')!=POLICY: raise ValueError('unsupported POI snapshot')
    claimed=d.get('poi_generation_id'); body={k:v for k,v in d.items() if k!='poi_generation_id'}
    if claimed!=canonical_digest(body): raise ValueError('POI generation digest mismatch')
    if not isinstance(d.get('records'),list) or not d['records']: raise ValueError('empty POI snapshot')
    ids=set()
    for r in d['records']:
        if r.get('poi_id') in ids or not isinstance(r.get('poi_id'),str) or not coordinates(r.get('lat'),r.get('lon')) or r.get('category_id') not in CATEGORIES or r.get('status') not in STATUS or r.get('access') not in ACCESS or r.get('fee') not in FEE: raise ValueError('invalid POI record')
        ids.add(r['poi_id'])
        if r['status']=='permanently_closed': raise ValueError('closed POI in active records')
        if not bbox_contains(d['bbox'],r['lat'],r['lon']): raise ValueError('POI outside snapshot bbox')
    return d


def load_for_pbf(path,pbf):
    d=read_snapshot(path)
    if d.get('mode')!='pbf_candidate' or d['sources']['osm'].get('pbf_sha256')!=sha256_file(pbf):
        raise ValueError('snapshot not bound to this exact PBF; refusing candidate build')
    return d


def write_new(path,data):
    p=Path(path); p.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='.'+p.name+'.',dir=p.parent)
    try:
        with os.fdopen(fd,'wb') as f:
            for chunk in canonical_chunks(data): f.write(chunk)
            f.write(b'\n'); f.flush(); os.fsync(f.fileno())
        os.link(tmp,p) # atomic, refuses overwrite; no mutable active pointer
    finally: os.unlink(tmp)


def legacy_tags(r):
    cid=r['category_id']; sub=r['subtype']; tags={}
    for key,values in OSM_TAGS.items():
        if values.get(sub)==cid:
            tags[key]=sub;break
    if not tags: raise ValueError('no legacy category adapter: '+str((cid,sub)))
    for k,v in (('name',r.get('name')),('brand',r.get('brand')),('addr:street',r.get('address')),('addr:city',r.get('city'))):
        if v: tags[k]=v
    if r['fee'] in ('paid','free'): tags['fee']='yes' if r['fee']=='paid' else 'no'
    return tags


def legacy_ids(records,reserved=()):
    """Legacy u32 POI-point projection; stable canonical identity remains the UUID.
    OSM node IDs are retained where available. R4.3 (14.12): a retained u32 that is already used (national scale:
    node ids above 2^32 fold, and ~1.5 M ids in a 2^32 space collide) no longer aborts the build. The first record in
    canonical poi_id order keeps the retained id; later colliding records and records without an OSM node get a
    deterministic synthetic id (sha256 probing). Collisions are counted and, when APEX_EVIDENCE_DIR is set, listed.
    """
    out={}; used=set(reserved); collided=[]
    ordered=sorted(records,key=lambda r:r['poi_id'])
    for r in ordered:
        ids=sorted(k for k in r['keys'] if re.fullmatch(r'osm:n\d+',k))
        if not ids: continue
        i=int(ids[0][5:]) & 0xffffffff
        if i==0 or i in used:
            collided.append((r['poi_id'],ids[0],i));continue
        used.add(i);out[r['poi_id']]=i
    for r in ordered:
        if r['poi_id'] in out: continue
        i=int.from_bytes(hashlib.sha256(r['poi_id'].encode()).digest()[:4],'little')
        while i==0 or i in used: i=(i+1)&0xffffffff
        used.add(i);out[r['poi_id']]=i
    if collided:
        print('legacy_ids: %d retained-id collisions rerouted to deterministic synthetic ids'%len(collided),flush=True)
        d=os.environ.get('APEX_EVIDENCE_DIR')
        if d:
            with open(os.path.join(d,'poi-id-collisions.json'),'w',encoding='utf-8') as f:
                json.dump({'rule':'R4.3 retained u32 collision -> synthetic id','count':len(collided),'records':[{'poi_id':a,'key':b,'u32':c,'assigned':out[a]} for a,b,c in collided]},f,ensure_ascii=False,indent=1)
    return out


def vector_replace(snapshot,path,allow_parking=True):
    """Replace only fuel/parking in existing vector POI layer. Preserve signals/peaks/springs."""
    path=Path(path); fd,tmp=tempfile.mkstemp(prefix='poi.',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as out, open(path,encoding='utf-8') as src:
            for line in src:
                f=json.loads(line)
                if (f.get('properties') or {}).get('amenity') in ('fuel','parking'):continue
                out.write(line)
            for r in snapshot['records']:
                cid=r['category_id']
                if cid!=10 and not (cid==19 and allow_parking):continue
                props={'amenity':'fuel' if cid==10 else 'parking','name':r.get('name') or r.get('brand') or ''}
                if cid==19 and r['fee'] in ('free','paid'):props['fee']='no' if r['fee']=='free' else 'yes'
                f={'type':'Feature','geometry':{'type':'Point','coordinates':[r['lon'],r['lat']]},'properties':props}
                if cid==19:f['tippecanoe']={'minzoom':14}
                out.write(json.dumps(f,ensure_ascii=False)+'\n')
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)


def main():
    p=argparse.ArgumentParser(description=__doc__); sp=p.add_subparsers(dest='command',required=True)
    prep=sp.add_parser('prepare'); inp=prep.add_mutually_exclusive_group(required=True);inp.add_argument('--osm');inp.add_argument('--pbf')
    for k in ('overture','bbox','osm-release','overture-release','out'):prep.add_argument('--'+k,required=True)
    prep.add_argument('--previous');prep.add_argument('--diagnostics');prep.add_argument('--max-records',type=int,default=500000);prep.add_argument('--min-overture',type=int,default=1)
    v=sp.add_parser('vector');v.add_argument('--snapshot',required=True);v.add_argument('--pbf',required=True);v.add_argument('--layer',required=True);v.add_argument('--no-parking',action='store_true')
    a=p.parse_args()
    if a.command=='vector': vector_replace(load_for_pbf(a.snapshot,a.pbf),a.layer,not a.no_parking);return 0
    if a.max_records<=0 or a.min_overture<=0:raise ValueError('positive budgets required')
    bbox=bbox_value(a.bbox); previous=read_snapshot(a.previous) if a.previous else None
    if a.pbf:
        # Use the caller-provided exact PBF (already scoped); never alter it.
        with tempfile.TemporaryDirectory(prefix='apex-poi-') as tmp:
            filtered=Path(tmp)/'poi.pbf';seq=Path(tmp)/'poi.geojsonseq'
            filters=[f'nwr/{key}='+','.join(values) for key,values in OSM_TAGS.items()]
            digest=sha256_file(a.pbf)
            info=json.loads(subprocess.run(['osmium','fileinfo','-j',a.pbf],check=True,capture_output=True,text=True).stdout)
            pbf_bbox=pbf_header_bbox(info)
            if not all(bbox_contains(bbox,y,x) for x,y in ((pbf_bbox[0],pbf_bbox[1]),(pbf_bbox[2],pbf_bbox[3]))): raise ValueError('Overture declared coverage does not contain PBF scope')
            bbox=pbf_bbox
            subprocess.run(['osmium','tags-filter',a.pbf,*filters,'-o',str(filtered)],check=True)
            subprocess.run(['osmium','export',str(filtered),'-f','geojsonseq','--add-unique-id=type_id','--show-errors','-o',str(seq)],check=True)
            d=prepare(seq,a.overture,bbox,a.osm_release,a.overture_release,digest,previous,a.max_records,a.min_overture,a.diagnostics)
            if digest!=sha256_file(a.pbf):raise ValueError('PBF changed during preparation')
    else:d=prepare(a.osm,a.overture,bbox,a.osm_release,a.overture_release,None,previous,a.max_records,a.min_overture,a.diagnostics)
    write_new(a.out,d)
    print(json.dumps({'poi_generation_id':d['poi_generation_id'],'records':len(d['records']),'stats':d['stats']},ensure_ascii=False));return 0


if __name__=='__main__':raise SystemExit(main())
