"""Read-only aggregate inspection of existing Nav files. Never emits IDs/names/coordinates.
Usage on a CONSISTENT COPY (preferred), not a live destructive operation:
python3 route_inventory.py --share COPY/share/nt1100 --data COPY/data
"""
import argparse
import collections
import json
from pathlib import Path
import time

SOURCES = {'apex','gpx','gh','graphhopper','local','demo','loop','ha','here','tomtom','osm'}


def inventory(share, data, now=None):
    now = time.time() if now is None else now
    nav = Path(share)/'nawigacja'
    ip, sp = nav/'trasy.json', Path(data)/'nawigacja.json'
    before_i, before_s = ip.read_bytes(), sp.read_bytes()
    idx, state = json.loads(before_i), json.loads(before_s)
    if not isinstance(idx.get('routes'),list) or not isinstance(state,dict):
        raise ValueError('invalid legacy schema')
    def files():
        return {(p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in (nav/'trasy').iterdir()
                if p.is_file() and not p.is_symlink() and p.suffix in {'.json','.ntr'}}
    first = files()
    ids = set(); duplicates = 0
    source=collections.Counter(); flags=collections.Counter(); age=collections.Counter()
    for r in idx['routes']:
        rid=r.get('id')
        if type(rid) is not int or rid<=0: raise ValueError('invalid legacy id')
        duplicates += rid in ids; ids.add(rid)
        src=r.get('source'); source[src if isinstance(src,str) and src in SOURCES else 'unknown_or_other']+=1
        flag=r.get('zapisana'); flags['saved' if flag is True else 'explicit_false_review' if flag is False else 'unknown_review']+=1
        created=r.get('created')
        if type(created) not in (int,float) or created<=0 or created>now: age['unknown']+=1
        else:
            d=(now-created)/86400
            age['<1d' if d<1 else '1-7d' if d<7 else '7-30d' if d<30 else '>=30d']+=1
    hist={x.get('rid') for x in state.get('current_history',[]) if isinstance(x,dict) and type(x.get('rid')) is int}
    rides={x.get('rid') for x in (state.get('jazdy') or {}).values() if isinstance(x,dict) and type(x.get('rid')) is int}
    pending={x.get('rid') for x in (state.get('przesylki') or {}).values() if isinstance(x,dict) and type(x.get('rid')) is int and x.get('stan')=='czeka'}
    current={idx['current']} if type(idx.get('current')) is int else set()
    names={f[0] for f in first}
    expected={f'{rid}.{ext}' for rid in ids for ext in ('json','ntr')}
    refs={'current':current,'ride_state_including_stale':rides,'pending_legacy':pending,'current_history_limited':hist}
    # Detect observable concurrent mutation; not a replacement for a quiesced backup.
    consistent=(before_i==ip.read_bytes() and before_s==sp.read_bytes() and first==files())
    return {'schema':1,'observed_stable':consistent,'index_records':len(idx['routes']),
            'duplicate_index_ids':duplicates,'sources':dict(source),'save_flags':dict(flags),'age':dict(age),
            'file_counts':{ext:sum(n.endswith(ext) for n in names) for ext in ('.json','.ntr')},
            'missing_index_files':len(expected-names),'unindexed_files':len(names-expected),
            'reference_counts':{k:len(v) for k,v in refs.items()},
            'missing_index_references':{k:len(v-ids) for k,v in refs.items()},
            'ride_archive_reference_coverage':'NOT_CHECKED','classification':'conservative; false is not permission to delete',
            'deletion_allowed':False}

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--share',required=True);p.add_argument('--data',required=True)
    a=p.parse_args();print(json.dumps(inventory(a.share,a.data),indent=2,sort_keys=True))
