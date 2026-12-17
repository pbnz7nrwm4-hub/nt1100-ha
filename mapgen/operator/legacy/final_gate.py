"""Independent, read-only gate. Structural PASS is NOT integration/publication approval."""
import argparse, hashlib, json, re, stat, tempfile, zipfile, shutil
from pathlib import Path, PurePosixPath
from kontrola_zgodnosci import kontrola
from beta_acceptance import inspect_graph, inspect_pmtiles, decode_ntap
MAX_TOTAL=40*1024**3
SECTIONS=('graph','addr','znaki','wys','siec','lod1','lod2','lod3','lod4')
OPTIONAL_EMPTY={'tlo_morze','tlo_jezioro','tlo_rzeka','tlo_brzeg','tlo_granica','tlo_droga','wybrzeze','granica','ferry','znaki','tlo_miasto','tree'}
STYLE_NAMES=('style.json','style-moto-day.json','style-moto-night.json','style-car-day.json','style-car-night.json')
def require(c,msg):
    if not c:raise ValueError(msg)
def digest(path):
    with Path(path).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest() if hasattr(hashlib,'file_digest') else _digest(f)
def _digest(f):
    h=hashlib.sha256()
    for b in iter(lambda:f.read(1048576),b''):h.update(b)
    return h.hexdigest()
def unique_json(raw):
    def pairs(xs):
        d={}
        for k,v in xs:
            require(k not in d,'duplicate JSON key '+k);d[k]=v
        return d
    return json.loads(raw,object_pairs_hook=pairs)
def inventory(z,side):
    seen=set();files={};total=0
    for i in z.infolist():
        n=i.filename; parts=n.rstrip('/').split('/');typ=stat.S_IFMT(i.external_attr>>16)
        require(n not in seen and '\\' not in n and not n.startswith('/') and all(p not in ('','.','..') for p in parts) and not re.match(r'^[A-Za-z]:',n) and typ in (0,stat.S_IFDIR if i.is_dir() else stat.S_IFREG),'unsafe member '+n)
        seen.add(n)
        if i.is_dir():continue
        total+=i.file_size;require(total<=MAX_TOTAL,'expanded size limit')
        with z.open(i) as f:actual=_digest(f)
        files[n]={'bytes':i.file_size,'sha256':actual}
    require(files==side['files'],'inventory mismatch (missing, extra, size or digest)')
    return files

def validate(path,side,caps):
    require(side.get('schema')==1 and side.get('publication_authorized') is False,'invalid evidence sidecar')
    for k in ('graph_generation_id','poi_generation_id','cartography_generation_id','core_manifest_sha256'):
        require(isinstance(side.get(k),str) and re.fullmatch(r'[0-9a-f]{64}',side[k]),'invalid '+k)
    require(side['package']=={'bytes':path.stat().st_size,'sha256':digest(path)},'outer map digest/size mismatch')
    with zipfile.ZipFile(path) as z:
        files=inventory(z,side); require(set(('manifest.json','map.pmtiles','poi.json','core/manifest.json',*STYLE_NAMES))<=files.keys(),'required artifacts missing')
        man=unique_json(z.read('manifest.json'));require(man.get('version')==1 and man.get('core')=='core' and man.get('tiles')=='map.pmtiles' and man.get('style')=='style.json','package contract mismatch')
        cm=unique_json(z.read('core/manifest.json'));require(side['core_manifest_sha256']==files['core/manifest.json']['sha256'],'core manifest binding')
        declared={'core/manifest.json'}
        for sec,items in [('files',cm['files'])]+[(s,cm[s]['cells']) for s in SECTIONS if s in cm]:
            for name,_,_ in items:
                n='core/'+name;require(n not in declared,'duplicate core declaration');declared.add(n)
        require({n for n in files if n.startswith('core/')}==declared,'unmanifested/missing core file')
        require({'core/a_index.nta','core/a_poi.nta'}<=declared,'address/POI indices absent')
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            for n in declared:
                require(PurePosixPath(n).parent==PurePosixPath('core'),'invalid core path')
                with z.open(n) as src,(root/PurePosixPath(n).name).open('wb') as dst:shutil.copyfileobj(src,dst)
            check=kontrola(root,caps,True,side);require(check['ok'],str(check['powody']))
        graph=inspect_graph(z)
        with z.open('map.pmtiles') as f:pm=inspect_pmtiles(f,files['map.pmtiles']['bytes'])
        ntap=decode_ntap(z.read('core/a_poi.nta')); pois=unique_json(z.read('poi.json'));require(isinstance(pois,list),'poi list expected')
        styles={n:unique_json(z.read(n)) for n in STYLE_NAMES};require(all(s.get('version')==8 and isinstance(s.get('layers'),list) for s in styles.values()),'style invalid')
        require(styles['style.json']==styles['style-moto-day.json'],'default style mismatch')
        optional_missing={}
        for n,s in styles.items():
            ids=[l['id'] for l in s['layers']];require(len(ids)==len(set(ids)),'duplicate style layers '+n)
            missing={l['source-layer'] for l in s['layers'] if l.get('source-layer') and l.get('source')=='apex'}-set(pm['layers'])
            require(missing<=OPTIONAL_EMPTY,'style references unknown absent layer '+n+': '+str(sorted(missing-OPTIONAL_EMPTY)))
            optional_missing[n]=sorted(missing)
        return {'status':'PASS_LAB_STRUCTURAL','publication_authorized':False,'integration_authorized':False,'caps_kind':'caller_supplied_not_device_attested','package':side['package'],'members_verified':len(files),'graph':graph,'pmtiles':pm,'poi_count':len(pois),'ntap_count':len(ntap),'styles':{n:len(s['layers']) for n,s in styles.items()},'optional_empty_layers':optional_missing}
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('map',type=Path);p.add_argument('sidecar',type=Path);p.add_argument('caps',type=Path);p.add_argument('--out',type=Path);a=p.parse_args()
    try:r=validate(a.map,unique_json(a.sidecar.read_bytes()),unique_json(a.caps.read_bytes()))
    except (ValueError,TypeError,KeyError,OSError,zipfile.BadZipFile) as e:r={'status':'FAIL','error':str(e),'publication_authorized':False,'integration_authorized':False}
    s=json.dumps(r,indent=2,ensure_ascii=False);print(s)
    if a.out:a.out.write_text(s+'\n')
    raise SystemExit(0 if r['status']=='PASS_LAB_STRUCTURAL' else 2)
