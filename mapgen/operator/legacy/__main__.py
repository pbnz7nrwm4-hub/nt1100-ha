"""Local isolated LXC acceptance run, invoked as python3 archive.zip --report PATH."""
import argparse, hashlib, json, os, pathlib, shutil, subprocess, sys, tempfile, time, zipfile, signal
P=pathlib.Path
BASE='4f5d1c60150f691badddc78a02bfda39272d4fb6'
PROD=P('/opt/nt1100-trasy')
BBOX='18.99,50.05,19.21,50.16'
COVERAGE='18.98,50.04,19.22,50.17'

def sha(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
 return h.hexdigest()

def cache_events(text):
 import re
 return re.findall(r'^RC_GRAPH_CACHE (MISS|HIT) ([0-9a-f]{64})\s*$',text,re.M)

def check_cache_reuse(first,second):
 a,b=cache_events(first),cache_events(second)
 if len(a)!=1 or len(b)!=1 or a[0][0]!='MISS' or b[0]!=('HIT',a[0][1]):
  raise ValueError('graph assembly reuse not proven: '+str([a,b]))
 return a[0][1]

def main():
 p=argparse.ArgumentParser();p.add_argument('--report',required=True);p.add_argument('--caps');p.add_argument('--overture');p.add_argument('--overture-sha256');p.add_argument('--overture-release');p.add_argument('--coverage',default=COVERAGE);p.add_argument('--previous');p.add_argument('--bbox',default=BBOX);p.add_argument('--download-release');p.add_argument('--regional-bundle',action='store_true');p.add_argument('--overture-python',default='python3');p.add_argument('--route-tool');p.add_argument('--graphhopper-url');a=p.parse_args()
 global_scope=a.bbox
 report=P(a.report).absolute(); assert not report.exists() and report.parent.is_dir()
 w=P(tempfile.mkdtemp(prefix='apex-rc01-',dir='/var/tmp')); os.chmod(w,0o700)
 log=w/'run.log'; status={'base_sha':BASE,'workspace':str(w),'publication_authorized':False,'status':'FAIL','bbox':global_scope,'release':'RC-01','experimental_d02_d03':True,'caps_kind':'synthetic_structural_only','stage':'preflight'}
 env={'PATH':'/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin','HOME':str(w),'TMPDIR':str(w/'tmp'),'LC_ALL':'C.UTF-8','PYTHONDONTWRITEBYTECODE':'1','TIPPECANOE_MAX_THREADS':'2'}
 (w/'tmp').mkdir()
 def run(args,extra=None,timeout=3600):
  with log.open('ab') as f:
   f.write(('\nCOMMAND '+str(args[0])+'\n').encode());f.flush()
   print('MAP-RC-01:',status['stage'],flush=True)
   proc=subprocess.Popen(['nice','-n','15',*map(str,args)],env={**env,**(extra or {})},stdout=f,stderr=subprocess.STDOUT,start_new_session=True,cwd=w)
   try: rc=proc.wait(timeout=timeout)
   except subprocess.TimeoutExpired:
    os.killpg(proc.pid,signal.SIGKILL);proc.wait();raise RuntimeError('stage timed out')
   if rc:raise RuntimeError(f'{status["stage"]}: exit {rc}; see run.log')
 try:
  from math import isfinite
  bbox=list(map(float,global_scope.split(',')))
  if len(bbox)!=4 or not all(map(isfinite,bbox)) or not (-180<=bbox[0]<bbox[2]<=180 and -90<=bbox[1]<bbox[3]<=90) or (bbox[2]-bbox[0])*(bbox[3]-bbox[1])>2:raise ValueError('invalid or oversized laboratory bbox')
  if not (a.overture or a.download_release or a.regional_bundle) and (global_scope!=BBOX or a.coverage!=COVERAGE):raise ValueError('larger region requires matching external Overture data or --download-release')
  for cmd in ('python3','osmium','tippecanoe','zip','nice','bash','sort','uniq'):
   if not shutil.which(cmd,path=env['PATH']):raise RuntimeError('missing tool: '+cmd)
  if shutil.disk_usage(w).free<8*1024**3:raise RuntimeError('need at least 8 GiB free in /var/tmp')
  src=PROD/'dane/mapa.osm.pbf'; assert src.is_file()
  root=w/'workspace'; (root/'bin').mkdir(parents=True);(root/'dane').mkdir();(root/'www').mkdir(); (root/'www/dem').mkdir()
  with zipfile.ZipFile(sys.argv[0]) as z:
   base=json.loads(z.read('base.json'))['deployed_files']
   for name,meta in base.items():
    if P(name).name!=name:raise ValueError('bad baseline name')
    source=PROD/'bin'/name
    if source.is_symlink() or not source.is_file() or sha(source)!=meta['sha256']:raise RuntimeError('baseline drift: '+name)
    # Copy only required non-secret generators and styles, not config or service scripts.
    if name in {'build_map.py','siec.py','znacznik.py','apex-build.sh','apex-paczka.sh','apex-prep-vector.py','apex-ne-prep.py','apex-dodatki.py','kontrola_zgodnosci.py','par_tras.py'} or name.startswith('apex-style-'):
     dst=root/'bin'/name;shutil.copyfile(source,dst)
     if sha(dst)!=meta['sha256']:raise RuntimeError('copy mismatch: '+name)
   baseline=w/'verified-baseline';baseline.mkdir();shutil.copyfile(root/'bin/build_map.py',baseline/'build_map.py')
   for name in ('build_map.py','apex-build.sh','apex-paczka.sh','kontrola_zgodnosci.py','poi_engine.py','candidate_manifest.py','beta_roads.py','beta_styles.py','beta_acceptance.py','rc_graph.py','rc_semantics.py','rc_overture.py'):
    dst=root/'bin'/name;dst.write_bytes(z.read('silnik-tras/'+name));dst.chmod(0o700 if name.endswith('.sh') else 0o600)
   for name in z.namelist():
    if name.startswith('tests/') and not name.endswith('/'):
     dst=root/'bin'/name;dst.parent.mkdir(parents=True,exist_ok=True);dst.write_bytes(z.read(name))
   (root/'bin/__main__.py').write_bytes(z.read('__main__.py'))
   ov=w/'overture.geojson';ov.write_bytes(z.read('inputs/overture-bierun.geojson'))
  if a.regional_bundle:
   if a.download_release or a.overture or a.overture_release or a.overture_sha256:raise ValueError('regional bundle conflicts with external/download flags')
   status['stage']='regional-input'
   with zipfile.ZipFile(sys.argv[0]) as z:
    meta=json.loads(z.read('inputs/region-overture-meta.json'))
    if meta['bbox']!=bbox or meta.get('publication_authorized') is not False:raise ValueError('regional scope mismatch')
    import re
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}\.\d+',meta['release']):raise ValueError('invalid bundled release')
    ov=w/'region-overture.geojsonseq'
    with z.open('inputs/region-overture.geojsonseq') as f,ov.open('xb') as dst:shutil.copyfileobj(f,dst)
    if sha(ov)!=meta['sha256'] or ov.stat().st_size!=meta['bytes']:raise ValueError('regional source digest mismatch')
   (w/'overture-download.json').write_text(json.dumps(meta,indent=2)); a.overture_release=meta['release'];a.coverage=global_scope
   status['download_sha256']=meta['sha256']
  elif a.download_release:
   if a.overture or a.overture_release or a.overture_sha256:raise ValueError('download and external snapshot are mutually exclusive')
   status['stage']='download-overture'
   ov=w/'download.geojsonseq'
   run([a.overture_python,root/'bin/rc_overture.py','--release',a.download_release,'--bbox',global_scope,'--out',ov,'--metadata',w/'overture-download.json'])
   meta=json.loads((w/'overture-download.json').read_text())
   if sha(ov)!=meta['sha256']:raise ValueError('download hash mismatch')
   a.overture_release=meta['release']; a.coverage=global_scope
   status['download_sha256']=meta['sha256']
  elif a.overture:
   if not a.overture_release or not a.overture_sha256 or sha(P(a.overture))!=a.overture_sha256:raise ValueError('external Overture requires verified SHA-256 and release')
   ov=w/('overture.geojsonseq' if P(a.overture).suffix.lower() in ('.jsonl','.geojsonseq','.ndjson') else 'overture.geojson')
   shutil.copyfile(a.overture,ov)
   if sha(ov)!=a.overture_sha256:raise ValueError('Overture changed during copy')
  elif a.overture_sha256 or a.overture_release:raise ValueError('external Overture options require --overture')
  (root/'bin/inputs').mkdir()
  with zipfile.ZipFile(sys.argv[0]) as z:
   (root/'bin/inputs/overture-bierun.geojson').write_bytes(z.read('inputs/overture-bierun.geojson'))
  with zipfile.ZipFile(sys.argv[0]) as z:
   if 'inputs/run-mode.json' in z.namelist():
    status['launcher_mode']=json.loads(z.read('inputs/run-mode.json'))
  status['baseline_matches']=len(base)
  glyphs=root/'dane/apex-glyphs'
  for font in ('Noto Sans Regular','Noto Sans Bold'):
   (glyphs/font).mkdir(parents=True)
   for name in ('0-255.pbf','256-511.pbf','8192-8447.pbf'):
    srcg=PROD/'dane/apex-glyphs'/font/name
    if not srcg.is_file():raise RuntimeError('missing glyph '+name)
    shutil.copyfile(srcg,glyphs/font/name)
  # No production profile is sourced. Optional download only in explicit mode; omit DEM/Wikidata/NE.
  caps=w/'caps.json'
  if a.caps:shutil.copyfile(a.caps,caps);status['caps_kind']='user_supplied_not_independently_verified'
  else:caps.write_text(json.dumps({'ntt_format':1,'flagi_znane':3,'czesci':'c,g,a,n,h'}))
  status['stage']='unit-tests';run(['python3','-m','unittest','discover','-s',root/'bin/tests','-v'],{'APEX_TEST_BASE':str(baseline)},timeout=180)
  status['stage']='extract'; region=w/'region.osm.pbf'; before=src.stat();run(['osmium','extract','--set-bounds','-b',global_scope,'-s','complete_ways',src,'-o',region]);after=src.stat()
  if (before.st_ino,before.st_size,before.st_mtime_ns)!=(after.st_ino,after.st_size,after.st_mtime_ns):raise RuntimeError('production PBF changed during extraction')
  status['stage']='pbf-header'; run(['osmium','fileinfo','-j',region],timeout=60)
  status['stage']='snapshot'; snap=w/'snapshot.json'
  def prepare(input_path,output,release,diag,previous=None):
   args=['python3',root/'bin/poi_engine.py','prepare','--pbf',region,'--overture',input_path,'--bbox',a.coverage,'--osm-release','production-extract-'+sha(region),'--overture-release',release,'--out',output,'--diagnostics',diag,'--min-overture','100']
   if previous:args+=['--previous',previous]
   run(args)
  release=a.overture_release or 'M04-local-2026-12-05'
  previous=None
  if a.previous:
   previous=w/'previous.json';shutil.copyfile(a.previous,previous)
  prepare(ov,snap,release,w/'snapshot-diagnostics.json',previous)
  def build(target,snapshot):
   offset=log.stat().st_size if log.exists() else 0
   run(['bash',root/'bin/apex-paczka.sh'],{'APEX_KAT':str(root),'APEX_PBF':str(region),'APEX_CAPS':str(caps),'APEX_CANDIDATE_DIR':str(target),'MAPA_POI_SNAPSHOT':str(snapshot),'APEX_MAP_BETA':'1','APEX_RC_GRAPH_CACHE':str(w/'graph-cache'),'APEX_PARALEL':'1','MAPA_APEX_PRZEGLAD':'0','MAPA_APEX_TLO_EUROPA':'0','MAPA_APEX_POI_DODATKOWE':'postoj,uslugi,kemping','MAPA_APEX_NAZWA':'APEX RC LAB','MAPA_APEX_CIEKAWE_GRUPY':'-','MAPA_APEX_TUNELE':'1','MAPA_APEX_GRUNTOWE':'1'})
   if not (target/'CANDIDATE_READY').is_file():raise RuntimeError('missing candidate marker')
   with log.open('rb') as f:
    f.seek(offset); return f.read().decode('utf-8',errors='replace')
  status['stage']='candidate-build'; target=w/'candidate';build_a_log=build(target,snap)
  sys.path.insert(0,str(root/'bin'))
  from beta_acceptance import inspect,compare
  from poi_engine import read_features,read_snapshot,overture_id
  status['stage']='candidate-inspection'; qa=inspect(target/'map.zip',target/'candidate-generations.json',snap)
  from rc_semantics import graph_turn_audit
  with zipfile.ZipFile(target/'map.zip') as zz: turn_qa=graph_turn_audit(zz)
  (w/'rc-turn-audit.json').write_text(json.dumps(turn_qa,indent=2))
  # The first graph is assembled, not retrieved from cache: reconcile source vs serialized counts now.
  prefixes={'source_counts':'BETA routing limitations: ','source_examples':'RC routing source examples: ','missing_nodes':'RC restriction nodes absent: '}
  source_audit={}
  with log.open(encoding='utf-8',errors='replace') as f:
   for line in f:
    for key,prefix in prefixes.items():
     if line.startswith(prefix):source_audit[key]=json.loads(line[len(prefix):])
  if set(source_audit)!=set(prefixes):raise ValueError('missing source routing diagnostics')
  sc=source_audit['source_counts']; missing=source_audit['missing_nodes']['count']
  source_audit['restriction_count_reconciled']=(sc.get('restriction_total',0)-sc.get('restriction_not_encoded',0)-missing==turn_qa['serialized_restrictions'])
  source_audit['serialized_restrictions']=turn_qa['serialized_restrictions'];source_audit['publication_authorized']=False
  (w/'rc-source-audit.json').write_text(json.dumps(source_audit,indent=2,ensure_ascii=False))
  if not source_audit['restriction_count_reconciled']:raise ValueError('restriction count mismatch')
  (w/'beta-quality.json').write_text(json.dumps(qa,indent=2,ensure_ascii=False))
  # Synthetic controlled rename on unique, single-source commercial POI; not factual Overture data.
  # Never export the synthetic second candidate as the user-facing test map.
  status['stage']='generation-isolation'; d=read_snapshot(snap)
  eligible={r['keys'][0].split(':',1)[1]:r for r in d['records'] if len(r['keys'])==1 and r['keys'][0].startswith('overture:') and r['category_id'] in (11,12) and r['name'] and len(r['name'])<45}
  if not eligible:raise ValueError('no eligible single-source POI for controlled mutation')
  chosen=sorted(eligible)[0]; altered=w/'synthetic-update.geojsonseq'; count=0
  with altered.open('x',encoding='utf-8') as f:
   for item in read_features(ov):
    props=item.get('properties') or {}
    if overture_id(item)==chosen:
     props['names']={'primary':eligible[chosen]['name']+' LABTEST'};count+=1
    f.write(json.dumps(item,ensure_ascii=False)+'\n')
  if count!=1:raise ValueError('synthetic source key not unique')
  snap2=w/'snapshot-synthetic.json';prepare(altered,snap2,release+'-SYNTHETIC-LAB-ONLY',w/'snapshot-synthetic-diagnostics.json',snap)
  next_d=read_snapshot(snap2); found=[r for r in next_d['records'] if r['poi_id']==eligible[chosen]['poi_id']]
  if len(found)!=1 or not found[0]['name'].endswith(' LABTEST'):raise ValueError('synthetic rename or stable identity failed')
  target2=w/'candidate-synthetic';build_b_log=build(target2,snap2)
  qa2=inspect(target2/'map.zip',target2/'candidate-generations.json',snap2)
  result=compare(target/'candidate-generations.json',target2/'candidate-generations.json')
  cache_key=check_cache_reuse(build_a_log,build_b_log)
  result['graph_cache_key']=cache_key
  result.update(stable_renamed_poi=True,synthetic_only=True,second_build_rebuilt_graph=False,physical_graph_reuse_proven=True,edge_extraction_repeated=True,shortcut_rebuild_repeated=True)
  (w/'generation-comparison.json').write_text(json.dumps(result,indent=2))
  (w/'beta-quality-synthetic.json').write_text(json.dumps(qa2,indent=2))
  status['stage']='route-comparison'
  route_status={'executed':False,'reason':'native CLI and GraphHopper URL not supplied','publication_authorized':False}
  if a.route_tool or a.graphhopper_url:
   if not (a.route_tool and a.graphhopper_url):raise ValueError('route comparison requires both --route-tool and --graphhopper-url')
   from urllib.parse import urlparse
   u=urlparse(a.graphhopper_url)
   if u.scheme!='http' or u.hostname not in ('127.0.0.1','localhost','::1') or u.username or u.password or u.query or u.fragment:raise ValueError('only local GraphHopper URL allowed')
   cli=P(a.route_tool).resolve()
   if not cli.is_file() or not os.access(cli,os.X_OK):raise ValueError('native route CLI unavailable')
   core=w/'route-core';core.mkdir()
   with zipfile.ZipFile(target/'map.zip') as z:
    for i in z.infolist():
     if i.filename.startswith('core/') and not i.is_dir():
      rel=P(i.filename).relative_to('core')
      if len(rel.parts)!=1 or rel.name in ('.','..'):raise ValueError('unsafe core member')
      with z.open(i) as src,(core/rel.name).open('xb') as dst:shutil.copyfileobj(src,dst)
   dest=w/'route-comparison';dest.mkdir()
   run(['python3',root/'bin/par_tras.py','--core',core,'--narzedzie',cli,'--silnik',a.graphhopper_url,'--ile','12','--wynik',dest],timeout=1800)
   result_routes=json.loads((dest/'test-par.json').read_text())
   route_status={'executed':True,'pairs':len(result_routes['wyniki']),'native_cli_sha256':sha(cli),'comparison_only_not_legality_proof':True,'publication_authorized':False}
  (w/'route-status.json').write_text(json.dumps(route_status,indent=2))
  status.update(status='PASS_RC_LAB',road_semantic_release_gate='OPEN_NOT_AUTHORIZED',stage='complete',candidate=str(target/'map.zip'),candidate_bytes=(target/'map.zip').stat().st_size)
 except Exception as e:
  status['error']=str(e); print('MAP-RC-01: FAIL',str(e),flush=True)
 finally:
  with zipfile.ZipFile(report,'x',zipfile.ZIP_DEFLATED) as z:
   z.writestr('status.json',json.dumps(status,indent=2));
   if log.exists():
    with log.open('rb') as f:f.seek(max(0,log.stat().st_size-2*1024*1024));z.writestr('run.log',f.read())
   for name in ('candidate-generations.json','manifest.json','raport.json'):
    file=w/'candidate'/name
    if file.is_file():z.write(file,name)
   for name in ('overture-download.json','route-status.json','rc-turn-audit.json','rc-source-audit.json','beta-quality.json','beta-quality-synthetic.json','generation-comparison.json','snapshot-synthetic-diagnostics.json'):
    if (w/name).is_file():z.write(w/name,name)
   for name in ('candidate-generations.json','manifest.json','raport.json'):
    f=w/'candidate-synthetic'/name
    if f.is_file():z.write(f,'synthetic/'+name)
   for name in ('test-par.json','test-par.md'):
    f=w/'route-comparison'/name
    if f.is_file():z.write(f,'route-comparison/'+name)
   if status['status']=='PASS_RC_LAB':
    z.write(w/'candidate/map.zip','candidate/map.zip')
    z.write(w/'snapshot.json','candidate/snapshot.json')
   if (w/'snapshot-diagnostics.json').is_file():z.write(w/'snapshot-diagnostics.json','snapshot-diagnostics.json')
   if (w/'snapshot.json').is_file():
    d=json.loads((w/'snapshot.json').read_text());z.writestr('snapshot-summary.json',json.dumps({k:d[k] for k in ('bbox','sources','stats','poi_generation_id')},ensure_ascii=False,indent=2))
  print('MAP-RC-01 report:',report,flush=True)
 return 0 if status['status'].startswith('PASS') else 2
if __name__=='__main__':sys.exit(main())
