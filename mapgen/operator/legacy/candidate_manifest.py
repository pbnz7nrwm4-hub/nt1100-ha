#!/usr/bin/env python3
"""Produce evidence for an isolated map candidate. No activation/publishing.
Sidecar is deliberately not a replacement for the existing client manifests.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import zipfile
from poi_engine import canonical, load_for_pbf, sha256_file, CATEGORIES, write_new
from kontrola_zgodnosci import kontrola

STYLE_NAMES=('style.json','style-moto-day.json','style-moto-night.json','style-car-day.json','style-car-night.json')
CARTO_ENV=('MAPA_APEX_PRZEGLAD','MAPA_APEX_TLO_EUROPA','MAPA_APEX_TLO_BBOX','MAPA_APEX_TUNELE','MAPA_APEX_LIMITY','MAPA_APEX_PASY','MAPA_APEX_GRUNTOWE','MAPA_APEX_BUDYNKI','MAPA_APEX_BUDYNKI_MIN_M2','MAPA_APEX_DRZEWA','MAPA_APEX_SZPALERY','MAPA_APEX_DRZEWA_PAS_M','MAPA_APEX_DRZEWA_LAS_MB','MAPA_APEX_ZNAKI_STOP','MAPA_APEX_PRZEJAZDY_KOLEJOWE','MAPA_APEX_BRODY','MAPA_APEX_PROMY','MAPA_APEX_SZCZYTY','MAPA_APEX_ZRODLA','MAPA_ZNAKI_V2','APEX_MAP_BETA')


def digest(x):return hashlib.sha256(canonical(x)).hexdigest()


def archive_integrity(pack,archive):
    """CRC and full content check, no extraction. Reject traversal/duplicates/symlinks."""
    expected={str(p.relative_to(pack).as_posix()):p for p in pack.rglob('*') if p.is_file()}
    seen=set(); members={}
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            name=info.filename; parts=PurePosixPath(name).parts
            if not parts or name.startswith('/') or '\\' in name or any(x in ('.','..') for x in name.rstrip('/').split('/')) or name in seen or stat.S_ISLNK(info.external_attr>>16):
                raise ValueError('unsafe archive member: '+name)
            seen.add(name)
            if info.is_dir():continue
            p=expected.get(name)
            if p is None or p.is_symlink() or p.stat().st_size!=info.file_size:raise ValueError('unexpected archive member: '+name)
            h=hashlib.sha256()
            with z.open(info) as f:
                for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
            actual=h.hexdigest()
            if actual!=sha256_file(p):raise ValueError('archive content mismatch: '+name)
            members[name]={'bytes':info.file_size,'sha256':actual}
    # Existing packaging deliberately excludes temporary reports, if present.
    if set(expected)-set(members):raise ValueError('archive missing staged files: '+','.join(sorted(set(expected)-set(members))[:10]))
    return members


def describe(pack,archive,pbf,snapshot_path,caps):
    pack=Path(pack);core=pack/'core';snapshot=load_for_pbf(snapshot_path,pbf)
    g=kontrola(core,caps)
    if not g['ok']:raise ValueError('core gate: '+'; '.join(g['powody']))
    man=json.loads((core/'manifest.json').read_text())
    required=('manifest.json','map.pmtiles','poi.json',*STYLE_NAMES)
    if not all((pack/n).is_file() and (pack/n).stat().st_size>0 for n in required):raise ValueError('missing package artifact')
    with (pack/'map.pmtiles').open('rb') as f:
        if (pack/'map.pmtiles').stat().st_size<127 or f.read(8)!=b'PMTiles\x03':raise ValueError('invalid PMTiles v3 header')
    for n in STYLE_NAMES:
        if json.loads((pack/n).read_text()).get('version')!=8:raise ValueError('invalid style: '+n)
    poi=json.loads((pack/'poi.json').read_text()); seen=set()
    known={(round(r['lat']*1e6),round(r['lon']*1e6),r['category_id']) for r in snapshot['records']}
    if not isinstance(poi,list):raise ValueError('poi.json must be array')
    for r in poi:
        key=(r.get('latE6'),r.get('lonE6')); cid=r.get('k')
        if key in seen or (*key,cid) not in known:raise ValueError('inconsistent legacy POI extras')
        seen.add(key)
    members=archive_integrity(pack,archive)
    declared={'core/manifest.json'} | {'core/'+x[0] for x in man['files']}
    for key in ('graph','addr','znaki','wys','siec','lod1','lod2','lod3','lod4'):
        declared.update('core/'+x[0] for x in man.get(key,{}).get('cells',[]))
    if {n for n in members if n.startswith('core/')} != declared:
        raise ValueError('core has unmanifested or missing files')
    graph_files={n:members['core/'+n] for n,_,_ in man.get('graph',{}).get('cells',[])}
    if not graph_files or 'core/a_index.nta' not in members or 'core/a_poi.nta' not in members:raise ValueError('required graph/address/POI index missing')
    pbf_sha=snapshot['sources']['osm']['pbf_sha256']
    root=Path(__file__).parent
    # Graph identity depends on exact native graph bytes, not POI snapshot or package build timestamp.
    graph_id=digest({'engine':'native_ntg','pbf_sha256':pbf_sha,'format':man['graph']['format'],'files':graph_files,'shortcut_files':{n:members['core/'+n] for n,_,_ in man.get('siec',{}).get('cells',[])}})
    # Cartography identity is the non-POI input/configuration identity. Actual artifact hashes separate.
    carto_id=digest({'pbf_sha256':pbf_sha,'styles':{n:members[n]['sha256'] for n in STYLE_NAMES},'generator':{n:sha256_file(root/n) for n in ('build_map.py','apex-build.sh','apex-prep-vector.py','beta_roads.py','beta_styles.py') if (root/n).is_file()},'options':{n:os.environ.get(n) for n in CARTO_ENV}})
    sidecar={'schema':1,'kind':'apex_map_candidate_evidence','graph_generation_id':graph_id,'graph_engine':'native_ntg','poi_generation_id':snapshot['poi_generation_id'],'cartography_generation_id':carto_id,'core_manifest_sha256':members['core/manifest.json']['sha256'],'package':{'bytes':Path(archive).stat().st_size,'sha256':sha256_file(archive)},'files':members,'poi_sources':snapshot['sources'],'poi_stats':snapshot['stats'],'publication_authorized':False}
    strict=kontrola(core,caps,True,sidecar)
    if not strict['ok']:raise ValueError('strict gate: '+'; '.join(strict['powody']))
    return sidecar


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('pack','archive','pbf','snapshot','caps','out'):p.add_argument('--'+k,required=True)
    a=p.parse_args();caps=json.loads(Path(a.caps).read_text());data=describe(a.pack,a.archive,a.pbf,a.snapshot,caps);write_new(a.out,data)
    print(json.dumps({k:data[k] for k in ('graph_generation_id','poi_generation_id','cartography_generation_id','publication_authorized')},ensure_ascii=False))


if __name__=='__main__':main()
