"""MAP-SR12-NI real source path, resolver side (NI-AUD-04).

Controlled path, local only:
  pinned OSM XML + pinned policy
    -> normal generator pipeline (osm_graph2.run with source resolution: SR-01..12,
       ir-graph.json.gz, source-resolution.json, emitted NTG2 graph)
    -> NI problem: source side re-derived here from the XML under the pinned policy
       (osm_graph2.Compiler way/barrier/relation semantics, NOT the emitted masks),
       explicit finite uncertainty domain, candidate = the ACTUAL emitted IR joined
       with the attributes decoded from the ACTUAL emitted NTG2 bytes
    -> ni_proof.prove (proposal) -> operator/ni_xml.py independent source check and
       SR-12 evidence -> operator/ni_evaluator.py (independent evaluator) -> SR-12
       accounting (operator/ni_sr12.py).

Uncertainty domain (never a guess, never narrowed):
  * a way whose base access/direction the policy cannot resolve: every recognised
    value of every unresolved key is substituted and the pinned policy recomputes
    both directions and both profiles; the domain is the set of distinct outcomes;
  * an UNKNOWN barrier: PASS / DESTINATION / CLOSED per affected profile, applied to
    every incident occurrence through the approved barrier cap;
  * an incomplete via-node restriction (SR-03/04): one value per credible member
    interpretation (source_resolution.interpretations), compiled by the policy.
Anything else that the policy leaves unresolved (lanes, physical, unmodelled or
conflicting conditionals, a way that is uncertain AND behind an unknown barrier,
conditional rules inside an uncertain outcome) is refused as UNSUPPORTED_SEMANTICS:
it stays a RELEASE_BLOCKER.  This module never opens a road, never changes the
build and never decides an ambiguity.
"""
import collections
import gzip
import hashlib
import importlib.util
import itertools
import json
from pathlib import Path

import osm_graph2 as OG
import source_resolution as SR
from access_policy import ALLOW, DENY, DEST, YES, NO, PROFILES as POLICY_PROFILES
from conditional import Conditions
import ni_proof as NP

ROOT = Path(__file__).resolve().parents[1]
ACCESS_SCOPES = ('access', 'vehicle', 'motor_vehicle', 'motorcar', 'motorcycle')
ACCESS_VOCAB = tuple(sorted(ALLOW | DENY | DEST))
ONEWAY_VOCAB = tuple(sorted(YES | NO | {'-1'}))
BARRIER_STATES = ('PASS', 'DESTINATION', 'CLOSED')
MAX_SUBSTITUTIONS = 4096
SCHEMA_ORIGIN = 'map-sr12-ni-real-origin/1'
BIT = {p: b for b, p in POLICY_PROFILES}


class Unsupported(Exception):
    """The real source cannot be represented exactly: typed NI status, fail closed."""
    def __init__(self, status, predicate, detail=''):
        super().__init__(f'{status}:{predicate}:{detail}')
        self.status, self.predicate, self.detail = status, predicate, detail


def file_sha256(p):
    with Path(p).open('rb') as stream:
        h = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def cluster_id(cluster):
    return 'SR12-' + NP.sha(cluster['members'])[:16]


def policy_sha256():
    m = hashlib.sha256()
    for name in ('access_policy.py', 'conditional.py', 'lane_policy.py', 'physical_policy.py'):
        m.update(name.encode() + b'\0' + (ROOT / 'generator' / name).read_bytes() + b'\0')
    return m.hexdigest()


def envelope():
    return json.loads((ROOT / 'inputs/ni/PROFILE-ENVELOPE-APPROVED.json').read_text())['profiles']


def pins_for(source, coverage, tzif_sha256, base_commit):
    return {'spec_sha256': NP.SPEC_SHA256, 'policy_sha256': policy_sha256(), 'envelope_sha256': NP.sha(envelope()),
            'tzif_sha256': tzif_sha256, 'coverage': list(coverage),
            'contract_sha256': file_sha256(ROOT / 'CONTRACT.md'), 'source_sha256': NP.sha(source), 'base_commit': base_commit}


def _graph2():
    spec = importlib.util.spec_from_file_location('ni_source_graph2', ROOT / 'reference' / 'graph2.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def binary_attributes(graph_dir):
    """Edge attributes decoded from the ACTUAL emitted NTG2 bytes: key -> attributes."""
    G2 = _graph2()
    out = {}
    cores = sorted((Path(graph_dir) / 'core').glob('*.ntg2'))
    if not cores:
        raise Unsupported('INCOMPLETE_SOURCE', 'candidate.binary_missing', str(graph_dir))
    for p in cores:
        b = p.read_bytes()
        _, _, nn, ne, npt, ns, _ = G2.read_header(b, G2.H, b'NTG2')
        nodes, off = G2.section(b, G2.H.size, G2.N, nn)
        edges, off = G2.section(b, off, G2.E, ne)
        pts, off = G2.section(b, off, G2.P, npt)
        for nid, _, _, first, deg in nodes:
            for row in G2.slices(edges, first, deg):
                eid, way, i0, i1, to, _, _, length, speed, cls, flags, surf, prio, curv, am, dm, sp, sc, no, nl, _ = row
                key = (way, i0, i1, nid, to)
                if key in out:
                    raise Unsupported('INCOMPLETE_SOURCE', 'candidate.binary_duplicate', str(key))
                out[key] = {'road_class': cls, 'flags': flags, 'surface': surf, 'access_mask': am, 'destination_mask': dm,
                            'length_m': length, 'shape_e6': [list(x) for x in G2.slices(pts, sp, sc)]}
    return out


def actual_candidate(build_dir):
    """Candidate = actual ir-graph.json.gz joined 1:1 with the actual NTG2 attributes."""
    build_dir = Path(build_dir)
    with gzip.open(build_dir / 'ir-graph.json.gz', 'rt', encoding='utf-8') as f:
        ir = json.load(f)
    attrs = binary_attributes(build_dir / 'graph')
    edges, seen = [], set()
    for e in ir['edges']:
        key = (e['way'], e['i0'], e['i1'], e['from'], e['to'])
        a = attrs.get(key)
        if a is None:
            raise Unsupported('INCOMPLETE_SOURCE', 'candidate.binary_mismatch', 'IR edge without NTG2 edge ' + e['label'])
        if (a['access_mask'], a['destination_mask'], a['length_m']) != (e['access_mask'], e['destination_mask'], e['length_m']):
            raise Unsupported('INCOMPLETE_SOURCE', 'candidate.binary_mismatch', 'masks/length differ ' + e['label'])
        seen.add(key)
        edges.append({'label': e['label'], 'way': e['way'], 'i0': e['i0'], 'i1': e['i1'], 'from': e['from'], 'to': e['to'],
                      'length_m': e['length_m'], 'access_mask': e['access_mask'], 'destination_mask': e['destination_mask'],
                      'road_class': a['road_class'], 'flags': a['flags'] & 1, 'surface': a['surface'], 'shape_e6': a['shape_e6']})
    extra = sorted(set(attrs) - seen)
    if extra:
        raise Unsupported('INCOMPLETE_SOURCE', 'candidate.binary_mismatch', 'NTG2 edge outside IR ' + str(extra[0]))
    conds = [{'kind': c['kind'], 'intervals': [list(x) for x in c['intervals']]} for c in ir['conditions']]
    rules = [{'edge': r['edge'], 'mask': r['mask'], 'condition': r['condition'], 'effect': r['effect']} for r in ir['access_rules']]
    groups = [{k: g[k] for k in ('relation', 'condition', 'mask', 'kind', 'patterns')} for g in ir['groups']]
    return {'edges': sorted(edges, key=lambda e: e['label']), 'access_rules': rules, 'groups': groups, 'conditions': conds,
            'coverage': list(ir['coverage'])}, ir


IR_FULL_SCHEMA = 'apex-sr-ir-full/1'
IR_SHARED = ('label', 'way', 'i0', 'i1', 'from', 'to', 'length_m', 'access_mask', 'destination_mask')


def actual_candidate_ir(build_dir):
    """D-MPF-20261211-01 (IR-only regional path, no binary): candidate = the actual ir-graph.json.gz joined
    1:1 by directed occurrence with the actual full IR sidecar ir-full.json.gz (unchanged Compiler.edges
    attributes after source resolution).  A missing, duplicate, extra or changed edge, rule, condition or group
    between the two files is INCOMPLETE_SOURCE candidate.ir_mismatch; the binary path is unchanged."""
    build_dir = Path(build_dir)
    with gzip.open(build_dir / 'ir-graph.json.gz', 'rt', encoding='utf-8') as f:
        ir = json.load(f)
    try:
        with gzip.open(build_dir / 'ir-full.json.gz', 'rt', encoding='utf-8') as f:
            full = json.load(f)
    except OSError:
        raise Unsupported('INCOMPLETE_SOURCE', 'candidate.ir_full_missing', str(build_dir))
    if full.get('schema') != IR_FULL_SCHEMA:
        raise Unsupported('INCOMPLETE_SOURCE', 'candidate.ir_mismatch', 'sidecar schema')
    by_key = {}
    for e in full['edges']:
        key = (e['way'], e['i0'], e['i1'], e['from'], e['to'])
        if key in by_key or e['label'] != '%d:%d:%d' % (e['way'], e['i0'], e['i1']):
            raise Unsupported('INCOMPLETE_SOURCE', 'candidate.ir_mismatch', 'sidecar duplicate or relabelled ' + str(key))
        by_key[key] = e
    edges, seen = [], set()
    for e in ir['edges']:
        key = (e['way'], e['i0'], e['i1'], e['from'], e['to'])
        a = by_key.get(key)
        if key in seen or a is None:
            raise Unsupported('INCOMPLETE_SOURCE', 'candidate.ir_mismatch', 'IR edge without sidecar edge ' + e['label'])
        if any(a.get(k) != e[k] for k in IR_SHARED):
            raise Unsupported('INCOMPLETE_SOURCE', 'candidate.ir_mismatch', 'sidecar differs from the IR ' + e['label'])
        seen.add(key)
        edges.append({'label': e['label'], 'way': e['way'], 'i0': e['i0'], 'i1': e['i1'], 'from': e['from'], 'to': e['to'],
                      'length_m': e['length_m'], 'access_mask': e['access_mask'], 'destination_mask': e['destination_mask'],
                      'road_class': a['road_class'], 'flags': a['flags'] & 1, 'surface': a['surface'],
                      'shape_e6': [list(x) for x in a['shape_e6']]})
    extra = sorted(set(by_key) - seen)
    if extra:
        raise Unsupported('INCOMPLETE_SOURCE', 'candidate.ir_mismatch', 'sidecar edge outside the IR ' + str(extra[0]))
    for k in ('access_rules', 'conditions', 'groups', 'coverage', 'source'):
        if full.get(k) != ir.get(k):
            raise Unsupported('INCOMPLETE_SOURCE', 'candidate.ir_mismatch', 'sidecar ' + k)
    conds = [{'kind': c['kind'], 'intervals': [list(x) for x in c['intervals']]} for c in ir['conditions']]
    rules = [{'edge': r['edge'], 'mask': r['mask'], 'condition': r['condition'], 'effect': r['effect']} for r in ir['access_rules']]
    groups = [{k: g[k] for k in ('relation', 'condition', 'mask', 'kind', 'patterns')} for g in ir['groups']]
    return {'edges': sorted(edges, key=lambda e: e['label']), 'access_rules': rules, 'groups': groups, 'conditions': conds,
            'coverage': list(ir['coverage'])}, ir



def visit_ordered_candidate_ir(build_dir, emit, ledger=None):
    """Visit the actual compiler-ordered IR projection without materializing it.

    The compiler writes both arrays in ascending way blocks, in identical
    occurrence order. Recheck that precondition, identity and uniqueness on
    BOTH streams; a nonconforming input is refused (not reordered silently).
    Full sidecar nodes remain pinned bytes, visited but not retained, as the
    NI candidate projection uses directed shapes rather than that array.
    Callback output is provisional until the function returns successfully.
    This is data binding, not a local context or proof/admission decision.
    """
    from ni_ir_reader import EdgeCursor
    b = Path(build_dir)
    charge = (lambda: ledger.take('transition_checks')) if ledger is not None else (lambda: None)
    way = None
    seen = set()
    count = 0
    try:
        with EdgeCursor(b / 'ir-full.json.gz', {'nodes': lambda _: charge()}) as full, \
             EdgeCursor(b / 'ir-graph.json.gz') as graph:
            for f, g in itertools.zip_longest(full.edges(), graph.edges()):
                charge()
                if f is None or g is None:
                    raise ValueError('missing or extra occurrence')
                key = tuple(f[k] for k in ('way', 'i0', 'i1', 'from', 'to'))
                if any(type(x) is not int for x in key) or any(type(g[k]) is not int for k in ('way','i0','i1','from','to')):
                    raise ValueError('invalid occurrence identity')
                if f['label'] != '%d:%d:%d' % key[:3] or any(f[k] != g[k] for k in IR_SHARED):
                    raise ValueError('sidecar/graph shared fields or order')
                if way != key[0]:
                    if way is not None and key[0] <= way:
                        raise ValueError('not compiler way order')
                    way, seen = key[0], set()
                if key[1:3] in seen:
                    raise ValueError('duplicate interval occurrence')
                seen.add(key[1:3])
                emit({**{k: g[k] for k in IR_SHARED}, 'road_class': f['road_class'], 'flags': f['flags'] & 1,
                      'surface': f['surface'], 'shape_e6': [list(x) for x in f['shape_e6']]})
                count += 1
            fm, gm = full.finish(), graph.finish()
        if fm.get('schema') != IR_FULL_SCHEMA:
            raise ValueError('sidecar schema')
        for field in ('access_rules', 'conditions', 'groups', 'coverage', 'source'):
            if field not in fm or field not in gm or fm[field] != gm[field]:
                raise ValueError('sidecar ' + field)
        return gm, count
    except (OSError, KeyError, TypeError, ValueError) as e:
        raise Unsupported('INCOMPLETE_SOURCE', 'candidate.ir_mismatch', str(e)) from e


def ordered_candidate_ir(build_dir, ledger=None):
    edges = []
    ir, _ = visit_ordered_candidate_ir(build_dir, edges.append, ledger)
    return {'edges': sorted(edges, key=lambda e: e['label']),
            'access_rules': [{k: r[k] for k in ('edge', 'mask', 'condition', 'effect')} for r in ir['access_rules']],
            'groups': [{k: g[k] for k in ('relation', 'condition', 'mask', 'kind', 'patterns')} for g in ir['groups']],
            'conditions': [{'kind': c['kind'], 'intervals': [list(x) for x in c['intervals']]} for c in ir['conditions']],
            'coverage': list(ir['coverage'])}, ir

def _cap(mode, state):
    if state == 'PASS':
        return mode
    if state == 'DESTINATION':
        return 2 if mode else 0
    return 0


def _combine(states):
    st = 'PASS'
    for s in states:
        st = s if st == 'PASS' or (st == 'DESTINATION' and s != 'PASS') else st
    return st


def _mode(am, dm, bit):
    return 0 if not am & bit else 2 if dm & bit else 1


def _unresolved_keys(t):
    keys = []
    for k, v in sorted(t.items()):
        parts = k.split(':')
        if 'conditional' in parts or 'lanes' in parts:
            continue
        if parts[0] in ACCESS_SCOPES and v not in ALLOW | DENY | DEST:
            keys.append((k, ACCESS_VOCAB))
        elif parts[0] == 'oneway' and v not in YES | NO | {'-1'}:
            keys.append((k, ONEWAY_VOCAB))
    return keys


class SourceModel:
    """Source side of one NI problem, re-derived from the pinned XML under the pinned policy."""

    def __init__(self, xml, start, end, tz, *, storage=None):
        self.versions = {} if storage is None else storage.mapping()
        self.nodes, self.ways, self.rels, self.barriers = OG.read_xml(xml, self.versions, storage=storage)
        self.c = OG.Compiler(self.nodes, self.ways, self.rels, self.barriers, Conditions(start, end, tz), edge_storage=storage.compiler_edges() if storage is not None else None)
        self.c.build_edges()
        self.c.build_relations()
        self.ledger = {(r['kind'], r['id']): r for r in self.c.ledger}
        self.vars, self.groups, self.relations = [], [], {}
        self.occ = {}
        self.unknown_barriers = {}
        self.charge = None                   # optional work hook (D-MPF-20261211-01: construction charged to the account)

    def _charge(self, kind):
        if self.charge is not None:
            self.charge(kind)

    # ---------------------------------------------------------------- ways
    def _barrier(self, n, prof, d):
        if n not in self.barriers:
            return 'PASS'
        return OG.barrier_mode(self.barriers[n], prof, d)[0]

    def _way_modes(self, wid, t):
        """Per direction (am, dm, rules, why) from the pinned policy."""
        out = {}
        for d in ('forward', 'backward'):
            am, dm, rr, pm, why = self.c.way_access(wid, t, d)
            out[d] = (am, dm, list(rr), why)
        return out

    def build_occurrences(self, ways=None):
        """ways: optional set of way ids (AM01 regional fragment): occurrences, uncertainty domains and barrier
        variables of exactly these ways (the rest of a local XML only makes their junction cuts exact)."""
        c = self.c
        uncertain_ways = {}
        for wid, (refs, t) in (self.ways.sorted_int_items() if hasattr(self.ways, "sorted_int_items") else sorted(self.ways.items())):
            if not c.byway.get(wid) or (ways is not None and wid not in ways):
                continue
            led = self.ledger.get(('way', wid), {})
            modes = self._way_modes(wid, t)
            whys = {x for m in modes.values() for x in m[3]}
            if whys and led.get('status') != 'RESOLVED_MPF04_PHYSICAL_CLOSED':
                heads = {x.split(':')[0] for x in whys}
                if heads != {'UNKNOWN_BASE_ACCESS_OR_DIRECTION'}:
                    raise Unsupported('UNSUPPORTED_SEMANTICS', 'source.way_uncertainty_kind', f'way {wid}: {sorted(heads)}')
                uncertain_ways[wid] = (t, modes)
            for e in c.byway[wid]:
                d = 'forward' if e['i1'] > e['i0'] else 'backward'
                am, dm, rr, why = modes[d]
                acc, rules = {}, []
                for bit, prof in POLICY_PROFILES:
                    unres = OG.bit_unresolved(why, prof) if led.get('status') != 'RESOLVED_MPF04_PHYSICAL_CLOSED' else False
                    states = [self._barrier(n, prof, d) for n in sorted({e['from'], e['to']})]
                    if 'UNKNOWN' in states:
                        self.unknown_barriers.setdefault(next(n for n in sorted({e['from'], e['to']})
                                                              if self._barrier(n, prof, d) == 'UNKNOWN'), set()).add((e['label'], bit))
                        if unres:
                            raise Unsupported('UNSUPPORTED_SEMANTICS', 'source.uncertain_way_behind_unknown_barrier', e['label'])
                        if sum(1 for s in states if s == 'UNKNOWN') > 1:
                            raise Unsupported('UNSUPPORTED_SEMANTICS', 'source.two_unknown_barriers', e['label'])
                    st = _combine([s for s in states if s != 'UNKNOWN'])
                    if unres:
                        acc[str(bit)] = 0          # placeholder: every assignment patches it
                        continue
                    m = _cap(_mode(am, dm, bit), st)
                    acc[str(bit)] = m
                    for b, cid, eff in rr:
                        if b == bit and st != 'CLOSED':
                            rules.append([b, cid, 2 if st == 'DESTINATION' and eff == 1 else eff])
                self.occ[e['label']] = {
                    'way': wid, 'i0': e['i0'], 'i1': e['i1'], 'from': e['from'], 'to': e['to'], 'length_m': e['length_m'],
                    'road_class': e['road_class'], 'toll': bool(e['flags'] & 1), 'surface': e['surface'], 'public': True,
                    'shape_e6': [list(p) for p in e['shape_e6']], 'access': acc, 'rules': sorted(rules),
                    'physical': {}, 'physical_conditional': []}
                # consistency with the compiler's own (emitted, pre-SR) masks where the source is certain
                for bit, prof in POLICY_PROFILES:
                    certain = str(bit) in acc and not OG.bit_unresolved(why, prof) and \
                        all(self._barrier(n, prof, d) != 'UNKNOWN' for n in {e['from'], e['to']})
                    if certain and led.get('status') != 'RESOLVED_MPF04_PHYSICAL_CLOSED' and acc[str(bit)] != _mode(e['access_mask'], e['destination_mask'], bit):
                        raise Unsupported('INCOMPLETE_SOURCE', 'source.policy_inconsistent', f'{e["label"]}/{bit}')
        for wid, (t, modes) in sorted(uncertain_ways.items()):
            self._way_variable(wid, t, modes)
        for n, pairs in sorted(self.unknown_barriers.items()):
            self._barrier_variable(n, pairs)

    def _way_variable(self, wid, t, modes):
        keys = _unresolved_keys(t)
        if not keys:
            raise Unsupported('UNSUPPORTED_SEMANTICS', 'source.unresolved_key_unknown', f'way {wid}')
        combos = 1
        for _, vocab in keys:
            combos *= len(vocab)
        if combos > MAX_SUBSTITUTIONS:
            raise Unsupported('RESOURCE_LIMIT', 'source.substitutions', f'way {wid}: {combos}')
        labs = [e['label'] for e in self.c.byway[wid]]
        unc = sorted((l, bit) for l in labs for bit, prof in POLICY_PROFILES
                     if OG.bit_unresolved(modes['forward' if self.occ[l]['i1'] > self.occ[l]['i0'] else 'backward'][3], prof))
        outcomes = collections.defaultdict(list)
        for values in itertools.product(*[v for _, v in keys]):
            self._charge('assignments')
            t2 = dict(t)
            t2.update({k: v for (k, _), v in zip(keys, values)})
            m2 = self._way_modes(wid, t2)
            vec = []
            for l in labs:
                o = self.occ[l]
                d = 'forward' if o['i1'] > o['i0'] else 'backward'
                am, dm, rr, why = m2[d]
                if why:
                    raise Unsupported('UNSUPPORTED_SEMANTICS', 'source.substitution_unresolved', f'way {wid} {dict(zip([k for k, _ in keys], values))}: {why}')
                for bit, prof in POLICY_PROFILES:
                    st = _combine([self._barrier(n, prof, d) for n in sorted({o['from'], o['to']})])
                    m = _cap(_mode(am, dm, bit), st)
                    if (l, bit) in unc:
                        if any(b == bit for b, _, _ in rr):
                            raise Unsupported('UNSUPPORTED_SEMANTICS', 'source.uncertain_conditional', f'{l}/{bit}')
                        vec.append((l, bit, m))
                    elif m != o['access'][str(bit)]:
                        raise Unsupported('UNSUPPORTED_SEMANTICS', 'source.substitution_changes_certain_bit', f'{l}/{bit}')
            outcomes[tuple(vec)].append(dict(zip([k for k, _ in keys], values)))
        dom, effects, prov = [], {}, {}
        for i, (vec, subs) in enumerate(sorted(outcomes.items())):
            name = f'o{i + 1}'
            dom.append(name)
            effects[name] = [{'op': 'mode', 'occ': l, 'bit': b, 'mode': m} for l, b, m in vec]
            prov[name] = subs[0]
        self.vars.append({'id': f'way:{wid}', 'domain': dom, 'complete': True, 'effects': effects,
                          'provenance': f'pinned policy over every recognised value of {[k for k, _ in keys]} '
                                        f'({combos} substitutions, {len(dom)} distinct outcomes)'})

    def _barrier_variable(self, n, pairs):
        bits = sorted({b for _, b in pairs})
        dom, effects = [], {}
        for combo in itertools.product(BARRIER_STATES, repeat=len(bits)):
            self._charge('assignments')
            state = dict(zip(bits, combo))
            name = '/'.join(f'{b}:{s}' for b, s in zip(bits, combo))
            ops = []
            for l, bit in sorted(pairs):
                o = self.occ[l]
                d = 'forward' if o['i1'] > o['i0'] else 'backward'
                prof = POLICY_PROFILES[[b for b, _ in POLICY_PROFILES].index(bit)][1]
                if any(r[0] & bit for r in o['rules']):
                    raise Unsupported('UNSUPPORTED_SEMANTICS', 'source.conditional_behind_unknown_barrier', f'{l}/{bit}')
                refs, t = self.ways[o['way']]
                am, dm, rr, why = self._way_modes(o['way'], t)[d]
                other = [self._barrier(x, prof, d) for x in sorted({o['from'], o['to']}) if x != n]
                ops.append({'op': 'mode', 'occ': l, 'bit': bit, 'mode': _cap(_mode(am, dm, bit), _combine(other + [state[bit]]))})
            dom.append(name)
            effects[name] = ops
        self.vars.append({'id': f'barrier:{n}', 'domain': dom, 'complete': True, 'effects': effects,
                          'provenance': 'approved barrier rule leaves the state UNKNOWN: every barrier state per affected profile'})

    # ---------------------------------------------------------------- relations
    def build_relations(self, rels=None):
        """rels: optional set of relation ids (AM01 regional fragment: relations whose member ways all have
        their occurrences built)."""
        c = self.c
        by_rel = collections.defaultdict(list)
        for g in c.groups:
            by_rel[g['relation']].append(g)
        for rid, (mem, t) in sorted(self.rels.items()):
            if rels is not None and rid not in rels:
                continue
            row = c.relation_results.get(rid)
            self.relations[str(rid)] = {'version': self.versions.get(('relation', rid)), 'members': [list(m) for m in mem]}
            if row is None:
                raise Unsupported('INCOMPLETE_SOURCE', 'source.relation_unknown', str(rid))
            if not row['errors']:
                if any(p.get('status') == 'MPF03_INACTIVE_PROVED' for p in row['profiles']):
                    raise Unsupported('UNSUPPORTED_SEMANTICS', 'source.relation_mpf03', str(rid))
                gs = by_rel.get(rid, [])
                for k, g in enumerate(gs):
                    self.groups.append({'id': f'r{rid}:{k + 1}', 'relation': rid, 'version': self.versions.get(('relation', rid)),
                                        'condition': g['condition'], 'mask': g['mask'], 'kind': g['kind'],
                                        'patterns': [list(p) for p in g['patterns']]})
                if not gs:
                    closed = sorted(l for typ, w, r in mem if typ == 'way' for l in (e['label'] for e in c.byway.get(w, []))
                                    if all(self.occ[l]['access'][b] == 0 for b in ('1', '2')) and not self.occ[l]['rules'])
                    self.relations[str(rid)]['inactive'] = {'closed': closed, 'reason': 'compiled inactive by graph policy'}
                continue
            self._relation_variable(rid, mem, t)

    def _relation_variable(self, rid, mem, t):
        c = self.c
        rules = []
        for bit, prof in POLICY_PROFILES:
            try:
                rules += [(bit, prof, v, cid) for v, cid in c.relation_profile(t, prof)]
            except (ValueError, KeyError) as err:
                raise Unsupported('UNSUPPORTED_SEMANTICS', 'source.relation_rule', f'{rid}: {err}')
        values = sorted({v for _, _, v, _ in rules})
        if len(values) != 1:
            raise Unsupported('UNSUPPORTED_SEMANTICS', 'source.relation_values', f'{rid}: {values}')
        try:
            interps, multi = SR.interpretations(c, mem, values[0])
        except SR.Blocked as b:
            raise Unsupported('UNSUPPORTED_SEMANTICS', 'source.relation_interpretation', f'{rid}: {b}')
        dom, effects = [], {}
        for i, it in enumerate(interps):
            self._charge('assignments')
            name = f'i{i + 1}'
            ops = []
            for bit, prof, value, cid in rules:
                try:
                    seq, dead, _ = c.paths(SR.members_of(it), value, bit)
                except (ValueError, KeyError) as err:
                    raise Unsupported('UNSUPPORTED_SEMANTICS', 'source.relation_interpretation', f'{rid} {it}: {err}')
                for kind, pats in ((2 if value.startswith('only_') else 1, seq), (3, dead)):
                    if pats:
                        ops.append({'op': 'group', 'group': {'id': f'r{rid}:{name}:{bit}:{kind}:{cid}', 'relation': rid,
                                                             'version': self.versions.get(('relation', rid)), 'condition': cid,
                                                             'mask': bit, 'kind': kind, 'patterns': [list(p) for p in pats]}})
            dom.append(name)
            effects[name] = ops
        if not any(effects.values()):
            raise Unsupported('UNSUPPORTED_SEMANTICS', 'source.relation_no_effect', str(rid))
        self.vars.append({'id': f'relation:{rid}', 'domain': dom, 'complete': True, 'effects': effects,
                          'provenance': f'SR-03/04 credible member interpretations ({len(interps)}) compiled by the pinned policy'})

    def source(self):
        used = {n for o in self.occ.values() for n in (o['from'], o['to'])}
        used |= {i for r in self.relations.values() for typ, i, role in r['members'] if typ == 'node'}
        ways = {}
        for o in self.occ.values():
            w = o['way']
            ways[str(w)] = {'version': self.versions.get(('way', w)), 'refs': self.ways[w][0]}
        for r in self.relations.values():
            for typ, i, role in r['members']:
                if typ == 'way' and str(i) not in ways and i in self.ways:
                    ways[str(i)] = {'version': self.versions.get(('way', i)), 'refs': self.ways[i][0]}
        for w in ways.values():
            used |= set(w['refs'])
        return {'nodes': {str(n): list(self.nodes[n]) for n in sorted(used) if n in self.nodes},
                'ways': dict(sorted(ways.items())), 'relations': self.relations,
                'occurrences': dict(sorted(self.occ.items())), 'groups': self.groups,
                'conditions': [{'kind': r['kind'], 'intervals': [list(x) for x in r['intervals']]} for r in self.c.c.rows],
                'variables': sorted(self.vars, key=lambda v: v['id']), 'correlations': []}


def build_problem(xml, build_dir, start, end, tz, tzif_sha256, base_commit, cluster=None, seeds=None, scope_id=None,
                  control=None, parent=None, hops=4, controls=(), candidate_mode='binary', ledger=None, *, source_storage=None):
    """NI problem for one SR-12 cluster (cluster index into source-resolution.json) or for
    explicit seeds.  Raises Unsupported (typed) when the real source is not exactly
    representable; the caller records that status as the scope result (RELEASE_BLOCKER).
    candidate_mode: 'binary' (actual IR + NTG2, unchanged) or 'ir' (D-MPF-20261211-01 regional IR-only:
    actual IR + full IR sidecar, never a graph).  ledger: optional work ledger charged with every
    enumerated substitution / barrier state / interpretation (problem construction on the cluster account)."""
    build_dir = Path(build_dir)
    if candidate_mode not in ('binary', 'ir'):
        raise ValueError('candidate_mode')
    S = SourceModel(xml, start, end, tz, storage=source_storage) if source_storage is not None else SourceModel(xml, start, end, tz)
    if ledger is not None:
        S.charge = ledger.take
    S.build_occurrences()
    S.build_relations()
    src = S.source()
    del S
    if candidate_mode == 'binary':
        cand, ir = actual_candidate(build_dir)
    elif source_storage is not None:
        cand, ir = ordered_candidate_ir(build_dir, ledger)
    else:
        cand, ir = actual_candidate_ir(build_dir)
    sr_path = build_dir / 'source-resolution.json'
    sr12 = None
    seeds = list(seeds or [])
    if cluster is not None:
        rep = json.loads(sr_path.read_text())
        cl = rep['clusters'][cluster]
        if cl['status'] != 'ACCEPTED':
            raise Unsupported('INCOMPLETE_SOURCE', 'sr12.cluster_not_accepted', cluster_id(cl))
        excl = sorted([l, b] for l, b in cl['proof'].get('uncertain_edges_excluded_as_endpoints', []))
        sr12 = {'excluded': excl, 'cluster': cluster_id(cl), 'report_sha256': file_sha256(sr_path)}
        seeds = seeds or sorted(cl['proof'].get('affected_edges', []))
        scope_id = scope_id or cluster_id(cl)
    if not seeds:
        raise Unsupported('INCOMPLETE_DOMAIN', 'domain.seeds', 'no seeds')
    problem = {'schema': NP.SCHEMA_PROBLEM, 'pins': pins_for(src, (start, end), tzif_sha256, base_commit),
               'scope': {'id': scope_id or 'NI-REAL', 'control': control, 'parent': parent, 'seeds': sorted(seeds)},
               'source': src, 'candidate': cand, 'context': {'hops': hops}, 'controls': [dict(c) for c in controls],
               'origin': {'schema': SCHEMA_ORIGIN, 'xml_sha256': file_sha256(xml),
                          'ir_sha256': file_sha256(build_dir / 'ir-graph.json.gz'),
                          'source_resolution_sha256': file_sha256(sr_path) if sr_path.exists() else None,
                          'graph_manifest_sha256': file_sha256(build_dir / 'graph' / 'manifest.json') if candidate_mode == 'binary' else None,
                          'ir_source': ir.get('source'), 'pipeline': 'osm_graph2.run(source_resolution=True)'}}
    if candidate_mode == 'ir':
        problem['origin'].update(candidate_mode='IR_ONLY', ir_full_sha256=file_sha256(build_dir / 'ir-full.json.gz'),
                                 ir_manifest_sha256=file_sha256(build_dir / 'ir-manifest.json'),
                                 pipeline='osm_graph2.run(source_resolution=True, ledger_only=%s)' % (
                                     json.loads((build_dir / 'ir-manifest.json').read_text()).get('mode') == 'LEDGER_ONLY_IR'))
    if sr12:
        problem['sr12'] = sr12
    return problem
