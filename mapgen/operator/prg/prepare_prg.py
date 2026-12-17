import shapefile,json,pathlib,gzip,hashlib,collections,pyproj,sys,zipfile,tempfile,atexit,shutil
P=pathlib.Path
if len(sys.argv)!=3:raise SystemExit('usage: prepare_prg.py APEX-PRG.zip NEW_OUTPUT_DIR')
archive=P(sys.argv[1]);out=P(sys.argv[2]);out.mkdir(exist_ok=False);source=P(tempfile.mkdtemp(prefix='apex-prg-'));atexit.register(shutil.rmtree,source)
with zipfile.ZipFile(archive) as a:
 for n in a.namelist():
  if n.startswith(('A00_','A01_','A02_','A03_')) and P(n).name==n:a.extract(n,source)
levels=[('A00',2,0,1),('A01',4,4,16),('A02',6,7,380),('A03',7,9,2479)]
t=pyproj.Transformer.from_crs(4258,4326,always_xy=True); counts={}; entries=[]
def sha(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1<<20),b''): h.update(b)
 return h.hexdigest()
with gzip.open(out/'prg-lines.geojsonseq.gz','wt',encoding='utf-8',compresslevel=5) as w:
 for pre,level,z,n in levels:
  p=next(source.glob(pre+'*.shp')); r=shapefile.Reader(str(p),encoding='utf-8'); assert len(r)==n; ids=set(); points=0
  for sr in r.iterShapeRecords():
   d=sr.record.as_dict(); code=d['JPT_KOD_JE']; name=d['JPT_NAZWA_']; assert code and name and code not in ids; ids.add(code)
   sh=sr.shape; cuts=list(sh.parts)+[len(sh.points)]; rings=[]
   for a,b in zip(cuts,cuts[1:]):
    xx,yy=t.transform([q[0] for q in sh.points[a:b]],[q[1] for q in sh.points[a:b]])
    ring=[[round(x,7),round(y,7)] for x,y in zip(xx,yy)]; assert len(ring)>=4 and ring[0]==ring[-1]; points+=len(ring);rings.append(ring)
   f={'type':'Feature','properties':{'level':level,'teryt':code,'name':name},'geometry':{'type':'MultiLineString','coordinates':rings},'tippecanoe':{'minzoom':z}}
   w.write(json.dumps(f,ensure_ascii=False,separators=(',',':'))+'\n');entries.append({'level':level,'teryt':code,'name':name})
  counts[str(level)]={'features':n,'vertices':points,'source_files':{q.name:sha(q) for q in sorted(source.glob(p.stem+'.*'))}}
(out/'admin-index.json').write_text(json.dumps(entries,ensure_ascii=False,separators=(',',':'))+'\n')
(out/'PRG-PROVENANCE.json').write_text(json.dumps({'source':'APEX-PRG.zip, PRG GUGiK, snapshot files 2026-12-03','archive_sha256':sha(archive),'transform':'ETRS89 EPSG:4258 -> WGS84 EPSG:4326; boundaries from every ring, rounded 1e-7 degrees; no feature excluded','counts':counts,'geojsonseq_sha256':sha(out/'prg-lines.geojsonseq.gz'),'admin_index_sha256':sha(out/'admin-index.json')},ensure_ascii=False,indent=2)+'\n')
print(counts)
