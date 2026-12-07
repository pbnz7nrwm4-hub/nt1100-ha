"""Read-only aggregate inspection of existing Nav files. Never emits IDs/names/coordinates.
Usage on a CONSISTENT COPY (preferred), not a live destructive operation:
python3 route_inventory.py --share COPY/share/nt1100 --data COPY/data
"""
import argparse
import collections
import hashlib
import json
from pathlib import Path
import time

try:
    import legacy_ride_sessions as lrs
except ModuleNotFoundError:          # python -I: the script directory is not on sys.path
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import legacy_ride_sessions as lrs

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

CANDIDATE_AGE_H = 24     # proposal only: a candidate for a FUTURE decision, never a runtime deletion rule
PLAN_CATEGORIES = ('saved','protected_unknown','protected_active','protected_durable','archived',
                   'review_unclassified','technical_detached','technical_recent','technical_older_candidate')


def _stat_tree(*paths):
    """Digest of (path, size, mtime) of everything the dry-run reads: detects any concurrent/own mutation."""
    h = hashlib.sha256()
    for root in paths:
        root = Path(root)
        files = [root] if root.is_file() else sorted(p for p in root.rglob('*') if p.is_file()) if root.is_dir() else []
        for p in files:
            st = p.stat()
            h.update(('%s|%d|%d\n' % (p, st.st_size, st.st_mtime_ns)).encode())
    return h.hexdigest()


def retention_plan(share, data, now=None, v2_root=None, sessions_root=None):
    """READ-ONLY retention dry-run on a consistent COPY. Plans nothing executable: there is no deletion code
    path, no migration, and `deletion_authorized` is False in R8.2 for every input (see authorization_blockers).
    Output has only counts, byte sizes and reason labels: no names, coordinates, ids or blob content.
    Categories are disjoint and sum to index_records. The 24 h threshold is a proposal for a future decision."""
    now = time.time() if now is None else now
    nav = Path(share)/'nawigacja'
    ip, sp = nav/'trasy.json', Path(data)/'nawigacja.json'
    v2_root = Path(v2_root) if v2_root else Path(data)/'apex-route-v2'
    sessions_root = Path(sessions_root) if sessions_root else Path(data)/'legacy_ride_sessions'
    watched = (ip, nav/'trasy', sp, v2_root, sessions_root)
    fingerprint_before = _stat_tree(*watched)
    idx, state = json.loads(ip.read_bytes()), json.loads(sp.read_bytes())
    if not isinstance(idx.get('routes'), list) or not isinstance(state, dict):
        raise ValueError('invalid legacy schema')
    rows = []
    for r in idx['routes']:
        if not isinstance(r, dict) or type(r.get('id')) is not int or r['id'] <= 0:
            raise ValueError('invalid legacy id')
        rows.append(r)
    coverage = {'index': 'checked', 'legacy_state': 'checked'}
    hist = state.get('current_history')
    coverage['current_history'] = 'possibly_truncated' if isinstance(hist, list) and len(hist) >= 200 else \
        'checked' if isinstance(hist, list) or hist is None else 'malformed'
    sessions, session_files = [], 0
    if sessions_root.is_dir():
        coverage['legacy_ride_sessions'] = 'checked'
        for p in sorted(sessions_root.iterdir()):
            if p.name.endswith('.corrupt'):
                coverage['legacy_ride_sessions'] = 'corrupt_present'
            elif p.suffix == '.json':
                session_files += 1
                try:
                    rec = json.loads(p.read_bytes())
                    rids = {x['rid'] for x in rec['lines'].values()}
                    if rec.get('pending'):
                        rids.add(rec['pending']['rid'])
                    sessions.append({'rids': sorted(rids)})
                except (OSError, ValueError, KeyError, TypeError):
                    coverage['legacy_ride_sessions'] = 'unreadable'
    else:
        coverage['legacy_ride_sessions'] = 'absent_not_proof_of_no_sessions'
    v2_links = []
    ledger = v2_root/'ledger.json'
    if ledger.is_file():
        try:
            v2_links = lrs.v2_legacy_refs(json.loads(ledger.read_bytes()))
            coverage['v2_ledger'] = 'checked'
        except (OSError, ValueError, KeyError, TypeError):
            coverage['v2_ledger'] = 'unreadable'
    else:
        coverage['v2_ledger'] = 'absent_not_proof_of_no_references'
    coverage['ride_archive_reference_coverage'] = 'NOT_CHECKED'
    coverage['device_local_holds'] = 'NOT_CHECKABLE_OFFLINE'      # screen/Android caches may still hold route ids
    refs = lrs.build_references(idx, state, now, sessions=sessions, v2_links=v2_links)
    cats = {k: {'count': 0, 'bytes': 0, 'reasons': collections.Counter()} for k in PLAN_CATEGORIES}
    age = collections.Counter(); missing_files = 0
    def size(rid):
        nonlocal missing_files
        total = 0
        for ext in ('json', 'ntr'):
            f = nav/'trasy'/('%d.%s' % (rid, ext))
            try: total += f.stat().st_size
            except OSError: missing_files += 1
        return total
    for r in rows:
        rid = r['id']
        saved = r.get('zapisana') is True or r.get('library_user_saved') is True
        if saved and r.get('library_archived') is not True:
            cat, why = 'saved', ['explicit_save' if r.get('zapisana') is True else 'user_keep']
        elif refs['unknown']:
            cat, why = 'protected_unknown', refs['unknown']
        elif rid in refs['active']:
            cat, why = 'protected_active', refs['active'][rid]
        elif rid in refs['durable']:
            cat, why = 'protected_durable', refs['durable'][rid]
        elif r.get('library_archived') is True:
            cat, why = 'archived', ['reversible_archive']
        elif r.get('zapisana') is not False or r.get('library_technical') is not True:
            cat, why = 'review_unclassified', ['old_or_unknown_flags' if r.get('zapisana') is not False else 'false_without_technical_flag']
        elif isinstance(r.get('library_inventory'), dict):
            cat, why = 'technical_detached', [str(r['library_inventory'].get('reason') or 'unknown')[:24]]
        else:
            created = r.get('created')
            if type(created) in (int, float) and 0 < created <= now and (now - created) >= CANDIDATE_AGE_H*3600:
                cat, why = 'technical_older_candidate', ['unreferenced_technical_older_than_%dh' % CANDIDATE_AGE_H]
            else:
                cat, why = 'technical_recent', ['unreferenced_technical_younger_or_unknown_age']
        c = cats[cat]; c['count'] += 1; c['bytes'] += size(rid); c['reasons'].update(why)
        created = r.get('created')
        d = (now-created)/86400 if type(created) in (int, float) and 0 < created <= now else None
        age['unknown' if d is None else '<1d' if d<1 else '1-7d' if d<7 else '7-30d' if d<30 else '>=30d'] += 1
    blockers = ['R8.2_has_no_physical_deletion', 'operator_acceptance_of_plan_missing', 'restore_test_on_isolated_copy_missing']
    blockers += ['coverage_'+k+'_'+v for k, v in sorted(coverage.items()) if v not in ('checked',)]
    stable = fingerprint_before == _stat_tree(*watched)
    return {'schema': 1, 'read_only': True, 'observed_stable': stable, 'index_records': len(rows),
            'categories': {k: {'count': v['count'], 'bytes': v['bytes'], 'reasons': dict(v['reasons'])} for k, v in cats.items()},
            'category_sum_matches_index': sum(v['count'] for v in cats.values()) == len(rows),
            'age': dict(age), 'missing_index_files': missing_files, 'session_files': session_files,
            'coverage': coverage, 'history_may_be_truncated': refs['history_may_be_truncated'],
            'proposal': {'threshold_hours': CANDIDATE_AGE_H, 'status': 'candidate_for_future_decision_not_a_runtime_rule'},
            'deletion_authorized': False, 'authorization_blockers': blockers}


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--share',required=True);p.add_argument('--data',required=True)
    p.add_argument('--plan',action='store_true',help='R8.2 read-only retention dry-run (counts/reasons only)')
    a=p.parse_args();print(json.dumps((retention_plan if a.plan else inventory)(a.share,a.data),indent=2,sort_keys=True))
