#!/usr/bin/env python3
"""Combine actual country assets and verified GRAPH2, never produce production import at outer root."""
import collections,hashlib,json,pathlib,shutil,sys,zipfile,zlib,struct
P=pathlib.Path; HERE=P(__file__).resolve().parent
sys.path.insert(0,str(HERE/'legacy'))
from beta_acceptance import inspect_pmtiles,decode_ntap
sys.path.insert(0,str(HERE/'graph/code/reference'))
from graph2 import digest_inventory

def need(x,msg):
 if not x:raise RuntimeError(msg)
def read(p):return json.loads(P(p).read_text())
def write(p,x):P(p).write_text(json.dumps(x,ensure_ascii=False,indent=2,sort_keys=True)+'\n')
def sha(p):
 h=hashlib.sha256()
 with P(p).open('rb') as f:
  for b in iter(lambda:f.read(1<<20),b''):h.update(b)
 return h.hexdigest()
def crc(p):
 v=0
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1<<20),b''):v=zlib.crc32(b,v)
 return v

def assemble(w):
 w=P(w);p=w/'offline-map';core=p/'core';ir=w/'ir';g=w/'graph-emission/offline-reference/graph';ev=w/'evidence';gate=read(ir/'pre-generation-gate.json');gm=read(g/'manifest.json');pr=read(w/'graph-emission/binary-ir-parity.json');sr=read(w/'graph-emission/binary-reference-read.json');source=read(w/'source.json');pins=read(HERE/'graph/PINS.json');spec=read(w/'build-inputs.json');snap=read(w/'poi-snapshot.json');cm=read(core/'manifest.json');legacy=read(p/'manifest.json')
 need(source['pbf_sha256']==spec['poland']['sha256'] and source['scope']=='POLAND_COUNTRY_LAB','country source identity');need(snap['sources']['osm']['pbf_sha256']==source['pbf_sha256'],'POI source identity')
 need(pr['status']=='PASS_BINARY_IR_PARITY_ONLY' and sr['status']=='PASS_BINARY_REFERENCE_STRUCTURAL_READ_ONLY' and gm['graph_generation_id']==pr['graph_generation_id']==sr['graph_generation_id'],'graph structural/IR parity absent')
 need(pr['edges']==gate['edges'] and pr['groups']==gate['groups'] and gm['graph_generation_id']==digest_inventory(gm['graph_files']),'graph counts or identity');need(gm['actual_source']==read(w/'routing-source.json'),'graph actual source');need(all(source[k]==v for k,v in gm['actual_source'].items()),'graph and map source mismatch')
 required=['map.pmtiles','style.json','style-moto-day.json','style-moto-night.json','style-car-day.json','style-car-night.json','poi.json','ciekawe.json','core/a_index.nta','core/a_poi.nta','core/manifest.json']
 for n in required:need((p/n).is_file() and (p/n).stat().st_size>0,'missing '+n)
 with (p/'map.pmtiles').open('rb') as f:pm=inspect_pmtiles(f,(p/'map.pmtiles').stat().st_size)
 need({'roads','poi','building','landcover','water','waterway','place','prg'}<=set(pm['layers']),'missing required vector layers')
 for n in required:
  if n.startswith('style'):
   st=read(p/n);need(st['version']==8 and any(l.get('source-layer')=='prg' for l in st['layers']),'PRG style absent')
 need((p/'style.json').read_bytes()==(p/'style-moto-day.json').read_bytes(),'default style differs')
 ntap=decode_ntap((core/'a_poi.nta').read_bytes());need(len(ntap)>0 and len(read(p/'poi.json'))>0 and len(read(p/'ciekawe.json'))>0,'empty POI or places')
 # Check nonrouting core inventory with CRC; refuse any legacy routing graph.
 declared={}
 for key,items in [('files',cm['files'])]+[(k,cm[k]['cells']) for k in ('graph','addr','znaki','wys','siec','lod1','lod2','lod3','lod4') if k in cm]:
  for name,size,c in items:
   need(P(name).name==name and name not in declared,'core inventory bad');q=core/name;need(q.is_file() and q.stat().st_size==size and crc(q)==c,'core CRC '+name);declared[name]=key
 need(set(declared)=={q.name for q in core.iterdir() if q.name!='manifest.json'},'unlisted core artifact')
 # Height source gaps remain explicit, not silently filled. All existing NTT cells must have an NTH tile.
 cells={q.stem[2:] for q in core.glob('c_*.ntt')}; heights={q.stem[2:] for q in core.glob('h_*.nth')};need(cells and heights,'missing cartography or elevation')
 missing=sorted(cells-heights);nodata=0; samples=0
 for q in core.glob('h_*.nth'):
  b=q.read_bytes();need(b[:4]==b'NTH1' and len(b)>=18 and (len(b)-18)%2==0,'bad NTH header'); a=struct.iter_unpack('<h',b[18:]);
  for (v,) in a:samples+=1;nodata+=v==-32768
 write(ev/'HEIGHT-COVERAGE.json',{'ntt_cells':len(cells),'nth_cells':len(heights),'missing_cells':missing,'samples':samples,'nodata_samples':nodata})
 need(not missing and not nodata,'DEM coverage incomplete; see HEIGHT-COVERAGE.json')
 # Do not allow mixed routing graphs.
 for name,key in declared.items():
  if key in ('graph','siec'):
   raise RuntimeError('legacy routing file generated in Graph2-only build: '+name)
 cm.pop('graph',None);cm.pop('siec',None)
 for x in gm['graph_files']:
  src=g/x['path'];need(src.stat().st_size==x['bytes'] and sha(src)==x['sha256'],'binary changed');dst=p/x['path'];need(not dst.exists(),'graph path collision');shutil.move(src,dst)
 need(not any(q.suffix in ('.ntg','.nto') for q in core.iterdir()),'mixed legacy graph')
 flags={'lab_status':'LAB_UNVALIDATED','not_for_navigation':True,'production_gate':'NO_GO','publication_authorized':False,'integration_authorized':False,'production_activation_authorized':False,'native_runtime':'NOT_RUN','unresolved_release_blockers':gate['compiler_blockers'],'accepted_warnings':gate.get('accepted_warnings'),'warning_policy':gate.get('warning_policy'),'source_missing_members_ignored':gate.get('source_missing_members_ignored'),'historical_regional_blockers':297,'ni_run3':'NOT_AUTHORIZED_NOT_RUN'}
 fields={k:gm[k] for k in ('graph_contract','graph_generation_id','graph_files','required_capabilities','condition_coverage_utc')};fields.update(flags,source=source)
 cm.update(fields);write(core/'manifest.json',cm)
 m={**gm,**fields,'role':'LAB_CANDIDATE','core':'core','tiles':'map.pmtiles','style':'style.json','region':'APEX POLAND GRAPH2 LAB — NOT FOR NAVIGATION','poi_generation_id':snap['poi_generation_id'],'bbox_wsen':spec['poland']['header']['boxes'][0],'build_provenance':{'generator_base':pins['candidate'],'storage_adapter_manifest_sha256':sha(HERE/'SHA256SUMS'),'source_ledger_sha256':sha(ir/'source-ledger.jsonl'),'osm_sha256':source['pbf_sha256'],'overture_sha256':source['overture_sha256'],'prg_sha256':read(HERE/'prg/PRG-PROVENANCE.json')['archive_sha256']}}
 write(p/'manifest.json',m);shutil.copyfile(HERE/'prg/admin-index.json',p/'admin-index.json');shutil.copyfile(HERE/'prg/PRG-PROVENANCE.json',ev/'PRG-PROVENANCE.json')
 write(ev/'LAB-MANIFEST.json',{**flags,'scope':'POLAND_COUNTRY_LAB','graph_generation_id':gm['graph_generation_id'],'nodes':sr['nodes'],'edges':sr['edges'],'groups':sr['groups'],'source':source,'pmtiles':pm,'poi_generation_id':snap['poi_generation_id'],'poi_snapshot_records':len(snap['records']),'named_poi_records':len(ntap),'regional_297_preserved_separately':True,'national_gate_original':gate,'admin_index_native_search':'NOT_RUN','map_native_read':'NOT_RUN','production_catalogue':False})
 # Keep country IR evidence, no duplicate enormous raw IRs in delivery (workspace retains them).
 for n in ('pre-generation-gate.json','source-closure.json','source-ledger.jsonl','source-resolution.json','ir-manifest.json'):shutil.move(ir/n,ev/('NATIONAL-'+n))
 with (ev/'NATIONAL-source-ledger.jsonl').open('rb') as f,(ev/'NATIONAL-UNRESOLVED.jsonl').open('xb') as o,(ev/'NATIONAL-WARNINGS.jsonl').open('xb') as wo:
  for l in f:
   st=json.loads(l)['status']
   if st.startswith('BLOCK'):o.write(l)
   elif st.startswith('WARN_'):wo.write(l)
 for n in ('emission.json','binary-ir-parity.json','binary-reference-read.json'):shutil.copyfile(w/'graph-emission'/n,ev/n)
 shutil.copyfile(w/'poi-snapshot.json',ev/'poi-snapshot.json')
 # Do not publish a root manifest. This is a quarantine transport for isolated evaluation only.
 zpath=w/'APEX-MAP-POLAND-GRAPH2-LAB-NOT_FOR_NAVIGATION.zip'; files=[q for base in (p,ev) for q in sorted(base.rglob('*')) if q.is_file()];need(not any(q.is_symlink() for q in files),'symlink in output')
 manifest={q.relative_to(w).as_posix():sha(q) for q in files};out=w/'SHA256SUMS';out.write_text(''.join(f'{h}  {n}\n' for n,h in sorted(manifest.items())))
 with zipfile.ZipFile(zpath,'x',zipfile.ZIP_STORED,allowZip64=True) as z:
  for q in files+[out]:z.write(q,q.relative_to(w).as_posix())
 with zipfile.ZipFile(zpath) as z:
  need(len(z.namelist())==len(set(z.namelist())) and set(z.namelist())==set(manifest)|{'SHA256SUMS'},'archive inventory')
  for n,h in manifest.items():
   x=hashlib.sha256()
   with z.open(n) as f:
    for b in iter(lambda:f.read(1<<20),b''):x.update(b)
   need(x.hexdigest()==h,'archive hash '+n)
 (w/(zpath.name+'.sha256')).write_text(sha(zpath)+'  '+zpath.name+'\n');print('LAB_BINARY_PACKAGE_COMPLETE',zpath,flush=True)
if __name__=='__main__':assemble(sys.argv[1])
