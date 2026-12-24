"""Private laboratory graph assembly cache; exact edge input and generator identity."""
import hashlib,json,os,shutil,tempfile,zlib
from pathlib import Path

def digest(path):
 h=hashlib.sha256()
 with open(path,'rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()

def key(edges,restrictions,code):
 return hashlib.sha256(json.dumps([digest(edges),sorted(restrictions),digest(code)],separators=(',',':')).encode()).hexdigest()

def assemble(edges,restrictions,out,cache,code,builder):
 out,cache=Path(out),Path(cache)
 cache.mkdir(mode=0o700,parents=True,exist_ok=True)
 k=key(edges,restrictions,code); slot=cache/k
 if slot.exists():
  m=json.loads((slot/'manifest.json').read_text()); graph=m['graph']
  if m['key']!=k or not graph['cells']:raise ValueError('invalid graph cache manifest')
  seen=set()
  for name,n,crc in graph['cells']:
   p=slot/name
   if Path(name).name!=name or not name.startswith('g_') or not name.endswith('.ntg') or name in seen or p.is_symlink() or p.stat().st_size!=n or digest(p)!=m['sha256'][name]:raise ValueError('graph cache mismatch: '+name)
   seen.add(name)
  for name in sorted(seen):
   if (out/name).exists():raise ValueError('graph output already exists')
   shutil.copyfile(slot/name,out/name)
  Path(edges).unlink()
  print('RC_GRAPH_CACHE HIT '+k,flush=True)
  return graph
 graph=builder(edges,restrictions,out)
 if not graph['cells']:raise ValueError('empty graph cache')
 with tempfile.TemporaryDirectory(dir=cache) as tmp:
  p=Path(tmp)/'entry';p.mkdir(); hashes={}
  for name,n,crc in graph['cells']:
   shutil.copyfile(out/name,p/name);hashes[name]=digest(p/name)
  (p/'manifest.json').write_text(json.dumps({'key':k,'graph':graph,'sha256':hashes}))
  p.rename(slot)
 print('RC_GRAPH_CACHE MISS '+k,flush=True)
 return graph
