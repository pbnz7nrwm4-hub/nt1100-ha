"""Optional explicit Overture download using the official Python API.
No automatic installation, persistent state change, or publication."""
import argparse, json, re, warnings
from pathlib import Path

def download(release,bbox,output,metadata):
 from overturemaps import record_batch_reader
 from overturemaps.core import get_latest_release
 from overturemaps.writers import copy,get_writer
 try:
  from overturemaps.core import StacIndexWarning
 except ImportError: pass
 else: warnings.simplefilter('error',StacIndexWarning)
 from poi_engine import bbox_value,sha256_file
 bbox=bbox_value(bbox); release=get_latest_release() if release=='latest' else release
 if not isinstance(release,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}\.\d+',release):raise ValueError('invalid Overture release ID')
 output,metadata=Path(output),Path(metadata)
 if output.exists() or metadata.exists():raise ValueError('download target exists')
 tmp=output.with_suffix(output.suffix+'.part')
 try:
  reader=record_batch_reader('place',bbox=bbox,release=release)
  if reader is None:raise ValueError('Overture reader unavailable')
  with get_writer('geojsonseq',str(tmp),schema=reader.schema) as writer:copy(reader,writer)
  if not tmp.is_file() or not tmp.stat().st_size:raise ValueError('empty download')
  tmp.rename(output)
  data={'release':release,'bbox':list(bbox),'sha256':sha256_file(output),'bytes':output.stat().st_size,'source':'Overture official Python API','publication_authorized':False}
  with metadata.open('x') as f:json.dump(data,f,indent=2)
  return data
 finally:
  if tmp.exists():tmp.unlink()
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--release',required=True);p.add_argument('--bbox',required=True);p.add_argument('--out',required=True);p.add_argument('--metadata',required=True);a=p.parse_args();print(json.dumps(download(a.release,a.bbox,a.out,a.metadata)))
