"""MAP-SR12-NI resolver-side proof proposal (normative NI/1.0-AM08).

NI is an additional sufficient proof of non-interference under SR-12.  This
module never grants access, never changes the emitted graph and never decides
a source ambiguity: it receives one scope problem (immutable source topology
with an explicit finite uncertainty domain, the actual candidate IR fragment
and the obligation register) and emits a proof PROPOSAL with typed status.
Only operator/ni_evaluator.py (independent source-based evaluator) can accept
a proposal; even then the status is scoped IR evidence and every scope stays a
RELEASE_BLOCKER until the separately authorised binary gate.

Normative model (shared serialization only; every decision is re-derived by the
evaluator and the fixture oracle with their own code):
  * symbols are directed source interval occurrences (label 'way:i0:i1');
    candidate edges map 1:1 by identity key or as a pure split chain;
  * product state (node, active maneuver occurrences, destination phase,
    effective hard-avoid mask of the current leg, last occurrence);
  * typed events: ('o',l) traversal, ('x',l,phase) exit, ('v',l,m) VIA after l,
    ('vi',l,m) VIA inside l, ('f',l,phase) finish after l with its end rights;
  * query domain (NI-AUD-01): profiles AUTO and MOTO always, every window
    class, both goal rights, every joint assignment, every hard-avoid class;
    initial contexts: route starts at nodes and snapped on occurrences with
    phase 0 (start_dest) or 1, and real entry traversals with phase 0, 1, 2;
  * S = synchronous prefix/accept inclusion C <= T_i for every assignment,
    query class and initial context (finish acceptance compared without the
    phase); E and K = projected prefix-language inclusion of T_i into C on the
    endpoint and continuation alphabets with exact events (no phase
    dominance); an obligation is skipped only for an occurrence that is
    uncertain AND carries a verified SR-12 exclusion for that profile (as a
    finish, VIA or start: a start snapped on it, or at a node all of whose
    incident occurrences are such excluded occurrences);
    B = arbitrary runtime block stretches as conservative superset of joint
    masks (S by geometry identity + monotonicity, E/K by stuck-point suffix
    search).
"""
import collections, copy, hashlib, itertools, json, math, time
from decimal import Decimal, InvalidOperation
from collections.abc import Mapping

SCHEMA_PROBLEM = 'map-sr12-ni-problem/1'
SCHEMA_CERT = 'map-sr12-ni/1'
SPEC_REVISION = 'NI/1.0-AM08'
SPEC_SHA256 = '05cb1a9bda64d36fe16288c9bb9b3bd2aeaf99efccd711954aec300d277a88ec'
STATUSES = ('PROVEN_NON_INTERFERENCE', 'COUNTEREXAMPLE', 'INCOMPLETE_SOURCE', 'INCOMPLETE_DOMAIN',
            'INCOMPLETE_BOUNDARY', 'UNSUPPORTED_SEMANTICS', 'CONFLICTING_OBLIGATIONS', 'RESOURCE_LIMIT',
            'INVALID_CERTIFICATE', 'NOT_RUN')
# Coordinator-approved maxima (NI-AM-05).  Never raised here; tests may only lower them.
CAPS = {'assignments': 4096, 'time_signatures': 65536, 'product_states': 2_000_000,
        'transition_checks': 20_000_000, 'cluster_wall_s': 120, 'worker_incremental_bytes': 512 * 2 ** 20}
COUNTERS = ('assignments', 'time_signatures', 'product_states', 'transition_checks')
PINS = ('spec_sha256', 'policy_sha256', 'envelope_sha256', 'tzif_sha256', 'coverage', 'contract_sha256',
        'source_sha256', 'base_commit')
RANK = {0: 0, 2: 1, 1: 2}            # CLOSED < DESTINATION < THROUGH
PROFILES = (1, 2)                     # AUTO, MOTO: mandatory query domain (NI-AUD-01), never taken from the scope
SCOPE_KEYS = {'id', 'control', 'parent', 'seeds', 'profiles'}
WINDOW_MAX = 86400
ENVELOPE_KEYS = ('maxaxleload', 'maxheight', 'maxlength', 'maxweight', 'maxweightrating', 'maxwidth')
PROFILE_NAME = {1: 'motorcar', 2: 'motorcycle'}
F_MOTORWAY, F_TOLL, F_DIRT, F_GRAVEL = 1, 2, 4, 8
AVOID_BITS = (F_MOTORWAY, F_TOLL, F_DIRT, F_GRAVEL)
FERRY_SOFT = 16


class NIBlock(Exception):
    def __init__(self, status, predicate, detail='', witness=None):
        assert status in STATUSES
        super().__init__(f'{status}:{predicate}:{detail}')
        self.status, self.predicate, self.detail, self.witness = status, predicate, detail, witness


def _validate_canonical(x):
    def chk(v):
        if isinstance(v, float):
            raise ValueError('float in canonical NI data')
        if isinstance(v, dict):
            for k, y in v.items():
                if not isinstance(k, str):
                    raise ValueError('non-string key in canonical NI data')
                chk(y)
        elif isinstance(v, (list, tuple)):
            for y in v:
                chk(y)
    chk(x)


def canon(x):
    _validate_canonical(x)
    return json.dumps(x, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def sha(x):
    # The same canonical bytes, consumed in bounded chunks rather than a full
    # Unicode string plus a second full UTF-8 bytes object.
    _validate_canonical(x)
    h = hashlib.sha256()
    pending = bytearray()
    for part in json.JSONEncoder(sort_keys=True, separators=(',', ':'), ensure_ascii=False).iterencode(x):
        pending.extend(part.encode('utf-8'))
        if len(pending) >= 65536:
            h.update(pending)
            pending.clear()
    h.update(pending)
    return h.hexdigest()


class Budget:
    """Deterministic work counters of one cluster.  A charge that would pass a
    cap is refused before the work starts (NI-AM-05).  Counters are never reset
    by repartition, cache or retry: callers pass the same Budget along."""
    def __init__(self, caps=None, clock=time.monotonic, carried=None):
        self.caps = dict(CAPS)
        for k, v in (caps or {}).items():
            if k not in self.caps or v > CAPS[k]:
                raise ValueError('NI caps can only be lowered')
            self.caps[k] = v
        self.n = {k: 0 for k in COUNTERS}
        for k, v in (carried or {}).items():
            self.n[k] = int(v)
        self.clock, self._tick, self._last = clock, 0, None
        self.t0 = self._read()

    def _read(self):
        """Clock reading, or None if it fails, is not a finite number or runs backwards."""
        try:
            v = self.clock()
        except Exception:                    # noqa: BLE001
            return None
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            return None
        if self._last is not None and v < self._last:
            return None
        self._last = v
        return v

    def wall(self, why):
        """NI-CLOSURE-02: a missing, non-finite or backwards time measurement blocks the proof."""
        now, t0 = self._read(), self.t0
        if now is None or isinstance(t0, bool) or not isinstance(t0, (int, float)) or not math.isfinite(t0):
            raise NIBlock('RESOURCE_LIMIT', 'limit.measurement_unavailable', why + ': invalid clock')
        if now - t0 > self.caps['cluster_wall_s']:
            raise NIBlock('RESOURCE_LIMIT', 'limit.cluster_wall_s', why)

    def charge(self, kind, k=1):
        if self.n[kind] + k > self.caps[kind]:
            raise NIBlock('RESOURCE_LIMIT', 'limit.' + kind, f'{self.n[kind]}+{k}>{self.caps[kind]}')
        self.n[kind] += k
        self._tick += 1
        if self._tick % 4096 == 0:
            self.wall('emergency wall guard')


# ---------------------------------------------------------------- hard avoid
def road_features(road_class, toll, surface):
    """D1 R3.1 feature mask (read-only reference): normalized class 11..15 ->
    1..5, motorway = class 1, toll flag, dirt = class 9 or dirt surface,
    gravel = gravel surface; unknown surface counts for both dirt and gravel."""
    cls = road_class - 10 if 11 <= road_class <= 15 else road_class
    f = 0
    if cls == 1:
        f |= F_MOTORWAY
    if toll:
        f |= F_TOLL
    if cls == 9 or surface == 2:
        f |= F_DIRT
    if surface == 1:
        f |= F_GRAVEL
    if surface == 3:
        f |= F_DIRT | F_GRAVEL
    return f


def effective_hard_mask(params):
    """Effective hard exclusion of one leg from frozen D1 parameters.  Unknown
    keys or encodings cannot confer a right: they block the domain."""
    allowed = {'hard', 'avoid', 'levels', 'motorway_level'}
    if not isinstance(params, dict) or set(params) - allowed:
        raise NIBlock('UNSUPPORTED_SEMANTICS', 'avoid.unknown_parameter', str(sorted(params)))
    hard = params.get('hard', 0)
    avoid = params.get('avoid', 0)
    levels = params.get('levels', {})
    if not (isinstance(hard, int) and 0 <= hard <= 15 and isinstance(avoid, int) and 0 <= avoid <= 31):
        raise NIBlock('UNSUPPORTED_SEMANTICS', 'avoid.unknown_encoding', 'hard/avoid range')
    eff = hard
    for k, lv in levels.items():
        if k not in ('1', '2', '4', '8') or not isinstance(lv, int) or not 0 <= lv <= 10:
            raise NIBlock('UNSUPPORTED_SEMANTICS', 'avoid.unknown_encoding', 'level ' + str(k))
        if avoid & int(k) and lv >= 5:
            eff |= int(k)
    ml = params.get('motorway_level')
    if ml is not None:
        if not isinstance(ml, int) or not 0 <= ml <= 10:
            raise NIBlock('UNSUPPORTED_SEMANTICS', 'avoid.unknown_encoding', 'motorway level')
        if avoid & F_MOTORWAY and (ml == 0 or ml >= 5):
            eff |= F_MOTORWAY
    return eff        # ferry bit 16 stays a soft factor; never a hard bit


# ---------------------------------------------------------------- problem load
def _need(cond, status, predicate, detail=''):
    if not cond:
        raise NIBlock(status, predicate, detail)


def _dec(v):
    try:
        d = Decimal(v)
    except (InvalidOperation, TypeError):
        return None
    return d if d.is_finite() and d > 0 else None


def load(problem, pins, envelope):
    """Validate pins, source reference closure, domain and candidate mapping.
    Returns a normalized internal model; raises NIBlock fail-closed."""
    _need(problem.get('schema') == SCHEMA_PROBLEM, 'INVALID_CERTIFICATE', 'problem.schema')
    pp = problem.get('pins', {})
    for k in PINS:
        _need(k in pins and pp.get(k) == pins[k], 'INCOMPLETE_SOURCE', 'pins.stale', k)
    _need(pins['spec_sha256'] == SPEC_SHA256, 'INCOMPLETE_SOURCE', 'pins.stale', 'spec')
    _need(pins['source_sha256'] == sha(problem['source']), 'INCOMPLETE_SOURCE', 'pins.stale', 'source bytes')
    src = problem['source']
    nodes = {int(k): tuple(v) for k, v in src['nodes'].items()}
    ways = {int(k): v for k, v in src.get('ways', {}).items()}
    rels = {int(k): v for k, v in src.get('relations', {}).items()}
    occ = {}
    keys = set()
    for lab, o in sorted(src['occurrences'].items()):
        w, i0, i1 = (int(x) for x in lab.split(':'))
        _need((w, i0, i1) == (o['way'], o['i0'], o['i1']) and i0 != i1, 'INCOMPLETE_SOURCE', 'source.occurrence_identity', lab)
        _need(w in ways and isinstance(ways[w].get('version'), int), 'INCOMPLETE_SOURCE', 'source.version_missing', lab)
        refs = ways[w]['refs']
        _need(0 <= i0 < len(refs) and 0 <= i1 < len(refs) and refs[i0] == o['from'] and refs[i1] == o['to'],
              'INCOMPLETE_SOURCE', 'source.reference_open', lab)
        _need(o['from'] in nodes and o['to'] in nodes, 'INCOMPLETE_SOURCE', 'source.member_missing', lab)
        sh = [tuple(p) for p in o['shape_e6']]
        _need(len(sh) >= 2 and sh[0] == nodes[o['from']] and sh[-1] == nodes[o['to']] and o['length_m'] >= 1,
              'INCOMPLETE_SOURCE', 'source.geometry', lab)
        key = (w, i0, i1, o['from'], o['to'])
        _need(key not in keys, 'INCOMPLETE_SOURCE', 'source.duplicate_occurrence', lab)
        keys.add(key)
        for b in ('1', '2'):
            _need(o['access'].get(b) in (0, 1, 2), 'INCOMPLETE_DOMAIN', 'source.unmodeled_uncertainty', lab)
        for r in o.get('rules', []):
            _need(len(r) == 3 and r[0] in (1, 2, 3) and r[2] in (0, 1, 2) and 1 <= r[1] <= len(src['conditions']),
                  'UNSUPPORTED_SEMANTICS', 'source.rule', lab)
        for k, v in o.get('physical', {}).items():
            _need(k in ENVELOPE_KEYS and _dec(v) is not None, 'UNSUPPORTED_SEMANTICS', 'physical.unparsed', f'{lab}:{k}')
        for k, v, c in o.get('physical_conditional', []):
            _need(k in ENVELOPE_KEYS and _dec(v) is not None and 1 <= c <= len(src['conditions']),
                  'UNSUPPORTED_SEMANTICS', 'physical.unparsed', f'{lab}:{k}')
        _need(o.get('surface') in (0, 1, 2, 3) and isinstance(o.get('road_class'), int), 'UNSUPPORTED_SEMANTICS', 'source.road_attributes', lab)
        occ[lab] = o
    exterior = _exterior(problem, nodes, ways, occ)
    partial = set(exterior['partial_ways']) if exterior else set()
    unrouted = set(exterior['unrouted_ways']) if exterior else set()
    # NI-AUD-01: every way segment in both directions (a one-way direction is an explicit CLOSED occurrence);
    # AM01: a declared partial way of a regional fragment carries exactly its occurrences incident to complete
    # nodes (the boundary); the rest of it is exterior.  A declared unrouted way is a relation member the pinned
    # compiler emits no occurrence for (not routable): it carries none, in either direction
    spans_by_direction = collections.defaultdict(list)
    for o in occ.values():
        a, b = o['i0'], o['i1']
        spans_by_direction[(o['way'], b > a)].append((min(a, b), max(a, b)))
    for w, wd in sorted(ways.items()):
        if w in unrouted:
            _need(not spans_by_direction.get((w, True)) and not spans_by_direction.get((w, False)),
                  'INCOMPLETE_SOURCE', 'source.unrouted_occurrence', f'way {w}')
            continue
        if w in partial:
            continue
        n = len(wd['refs']) - 1
        for fwd in (True, False):
            spans = sorted(spans_by_direction.get((w, fwd), ()))
            pos = 0
            for a, b in spans:
                _need(a == pos, 'INCOMPLETE_SOURCE', 'source.direction_missing', f'way {w} {"forward" if fwd else "backward"} at {pos}')
                pos = b
            _need(pos == n, 'INCOMPLETE_SOURCE', 'source.direction_missing', f'way {w} {"forward" if fwd else "backward"} to {n}')
    scope = problem.get('scope') or {}
    _need(set(scope) <= SCOPE_KEYS, 'INCOMPLETE_DOMAIN', 'domain.scope_narrowing', str(sorted(set(scope) - SCOPE_KEYS)))
    _need('profiles' not in scope or scope['profiles'] == list(PROFILES), 'INCOMPLETE_DOMAIN', 'domain.profiles',
          'the AUTO/MOTO query domain is mandatory and cannot be narrowed by the scope')
    _need(scope.get('seeds') and all(l in occ for l in scope['seeds']), 'INCOMPLETE_DOMAIN', 'domain.seeds')
    sr12 = problem.get('sr12') or {}
    _need(set(sr12) <= {'excluded', 'cluster', 'report_sha256'}, 'INCOMPLETE_SOURCE', 'sr12.unknown_field')
    exl = sr12.get('excluded', [])
    _need(isinstance(exl, list) and all(isinstance(x, list) and len(x) == 2 and x[0] in occ and x[1] in PROFILES for x in exl),
          'INCOMPLETE_SOURCE', 'sr12.exclusion_unknown')
    _need(not exl or (sr12.get('cluster') and sr12.get('report_sha256')), 'INCOMPLETE_SOURCE', 'sr12.unbound',
          'an exclusion needs the SR-12 cluster and report it comes from')
    conds = src['conditions']
    lo, hi = problem['pins']['coverage']
    for c in conds:
        _need(c['kind'] in (1, 2), 'UNSUPPORTED_SEMANTICS', 'condition.kind')
        prev = lo
        for a, b in c['intervals']:
            _need(prev <= a < b <= hi, 'UNSUPPORTED_SEMANTICS', 'condition.interval')
            prev = b
        _need(c['kind'] == 1 or not c['intervals'], 'UNSUPPORTED_SEMANTICS', 'condition.unknown_intervals')
    groups = {}
    for g in src.get('groups', []):
        _need(g['relation'] in rels, 'INCOMPLETE_SOURCE', 'source.member_missing', 'relation ' + str(g['relation']))
        for p in g['patterns']:
            for l in p:
                _need(l in occ, 'INCOMPLETE_SOURCE', 'source.group_edge_missing', l)
            _need(all(occ[a]['to'] == occ[b]['from'] for a, b in zip(p, p[1:])), 'INCOMPLETE_SOURCE', 'source.pattern_noncontiguous')
        _need(g['kind'] in (1, 2, 3) and g['mask'] in (1, 2, 3), 'UNSUPPORTED_SEMANTICS', 'source.group_kind')
        _need(g['condition'] == 0 or 1 <= g['condition'] <= len(conds), 'UNSUPPORTED_SEMANTICS', 'source.group_condition')
        _need(g['id'] not in groups, 'INCOMPLETE_SOURCE', 'source.duplicate_group', g['id'])
        groups[g['id']] = g
    represented_relations = {g['relation'] for g in groups.values()}
    represented_relations.update(p['group']['relation'] for v in src.get('variables', [])
                                 for ps in v['effects'].values() for p in ps if p['op'] == 'group')
    for rid, r in sorted(rels.items()):
        _need(isinstance(r.get('version'), int), 'INCOMPLETE_SOURCE', 'source.version_missing', 'relation ' + str(rid))
        for typ, i, role in r['members']:
            if typ == 'way':
                _need(i in ways, 'INCOMPLETE_SOURCE', 'source.member_missing', f'way {i} of {rid}')
            elif typ == 'node':
                _need(i in nodes, 'INCOMPLETE_SOURCE', 'source.member_missing', f'node {i} of {rid}')
            else:
                raise NIBlock('UNSUPPORTED_SEMANTICS', 'source.member_type', typ)
        if rid not in represented_relations:
            ina = r.get('inactive')
            _need(ina is not None, 'INCOMPLETE_SOURCE', 'source.restriction_group_missing', str(rid))
            for l in ina['closed']:
                _need(l in occ and all(occ[l]['access'][b] == 0 for b in ('1', '2')) and not occ[l].get('rules'),
                      'INCOMPLETE_SOURCE', 'source.inactive_unproven', f'{rid}:{l}')
    variables = []
    for v in src.get('variables', []):
        dom = v['domain']
        _need(dom and len(set(dom)) == len(dom), 'INCOMPLETE_DOMAIN', 'domain.empty', v['id'])
        _need(v.get('complete') is True, 'INCOMPLETE_DOMAIN', 'domain.incomplete', v['id'])
        if v.get('credible') is not None:
            _need(set(v['credible']) <= set(dom) and v['credible'], 'INCOMPLETE_DOMAIN', 'domain.superset_uncontained', v['id'])
        _need(sorted(v['effects']) == sorted(dom), 'INCOMPLETE_DOMAIN', 'domain.effect_missing', v['id'])
        for val, ps in v['effects'].items():
            for p in ps:
                if p['op'] in ('mode', 'rule', 'physical'):
                    _need(p['occ'] in occ, 'INCOMPLETE_SOURCE', 'source.member_missing', p['occ'])
                elif p['op'] == 'group':
                    for pat in p['group']['patterns']:
                        for l in pat:
                            _need(l in occ, 'INCOMPLETE_SOURCE', 'source.group_edge_missing', l)
                elif p['op'] == 'drop_group':
                    _need(p['group'] in groups, 'INCOMPLETE_SOURCE', 'source.member_missing', p['group'])
                else:
                    raise NIBlock('UNSUPPORTED_SEMANTICS', 'domain.patch', p['op'])
        variables.append(v)
    vids = [v['id'] for v in variables]
    _need(len(set(vids)) == len(vids), 'INCOMPLETE_DOMAIN', 'domain.duplicate_variable')
    corr = []
    for c in src.get('correlations', []):
        _need(all(x in vids for x in c['vars']), 'INCOMPLETE_DOMAIN', 'domain.correlation_unknown_variable')
        dom = {v['id']: v['domain'] for v in variables}
        for t in c['allowed']:
            _need(len(t) == len(c['vars']) and all(val in dom[x] for x, val in zip(c['vars'], t)),
                  'INCOMPLETE_DOMAIN', 'domain.correlation_value')
        corr.append((tuple(c['vars']), {tuple(t) for t in c['allowed']}))
    cand = _candidate(problem['candidate'], occ, nodes, problem['pins']['coverage'])
    _split_exactness(cand, groups, variables)
    return {'nodes': nodes, 'ways': ways, 'rels': rels, 'occ': occ, 'groups': groups, 'conds': conds, 'vars': variables, 'corr': corr,
            'cand': cand, 'scope': problem['scope'], 'controls': problem.get('controls', []), 'sr12_excluded': {(x[0], x[1]) for x in exl}, 'sr12': dict(sr12),
            'context': problem.get('context', {}), 'envelope': envelope, 'pins': dict(pp), 'exterior': exterior}


EXTERIOR_SCHEMA = 'map-sr12-ni-exterior/1'
EXTERIOR_FIELDS = {'schema', 'context', 'complete_nodes', 'partial_ways', 'unrouted_ways', 'regional', 'summary'}
EXTERIOR_REGIONAL = ('xml_sha256', 'ir_graph_sha256', 'ir_full_sha256', 'ir_manifest_sha256', 'source_ledger_sha256',
                     'source_resolution_sha256', 'ir_gate_sha256')
EXTERIOR_SUMMARY = 'ACCEPTED_REGIONAL_IR_EXTERIOR'


def _exterior(problem, nodes, ways, occ):
    """AM01 regional fragment declaration (None for an ordinary problem).  The problem is the context C plus
    its boundary: every source occurrence incident to a node of C that is not in C.  complete_nodes are the
    nodes whose whole regional incidence the fragment carries (verified independently against the pinned XML
    by operator/ni_xml.py); beyond the boundary the region is the exterior, bound by digest to the pinned
    sources and to the accepted regional IR gate.  Only the context/cut checks may use it."""
    ext = problem.get('exterior')
    if ext is None:
        return None
    _need(isinstance(ext, dict) and set(ext) == EXTERIOR_FIELDS and ext.get('schema') == EXTERIOR_SCHEMA,
          'INCOMPLETE_BOUNDARY', 'exterior.declaration')
    _need(ext['summary'] == EXTERIOR_SUMMARY, 'INCOMPLETE_BOUNDARY', 'exterior.summary')
    reg = ext['regional']
    _need(isinstance(reg, dict) and set(reg) == set(EXTERIOR_REGIONAL) and
          all(isinstance(reg[k], str) and len(reg[k]) == 64 for k in EXTERIOR_REGIONAL), 'INCOMPLETE_BOUNDARY', 'exterior.binding')
    for k in ('context', 'complete_nodes', 'partial_ways', 'unrouted_ways'):
        _need(isinstance(ext[k], list) and ext[k] == sorted(set(ext[k])), 'INCOMPLETE_BOUNDARY', 'exterior.' + k)
    _need(ext['context'] and all(l in occ for l in ext['context']), 'INCOMPLETE_BOUNDARY', 'exterior.context')
    _need(all(isinstance(n, int) and n in nodes for n in ext['complete_nodes']), 'INCOMPLETE_BOUNDARY', 'exterior.complete_nodes')
    _need(all(isinstance(w, int) and w in ways for w in ext['partial_ways']), 'INCOMPLETE_BOUNDARY', 'exterior.partial_ways')
    _need(all(isinstance(w, int) and w in ways for w in ext['unrouted_ways']) and not set(ext['unrouted_ways']) & set(ext['partial_ways']),
          'INCOMPLETE_BOUNDARY', 'exterior.unrouted_ways')
    return {'context': list(ext['context']), 'complete_nodes': list(ext['complete_nodes']),
            'partial_ways': list(ext['partial_ways']), 'unrouted_ways': list(ext['unrouted_ways']), 'regional': dict(reg),
            'summary': ext['summary']}


def _candidate(ir, occ, nodes, coverage):
    _need(list(ir['coverage']) == list(coverage), 'INCOMPLETE_SOURCE', 'candidate.coverage')
    edges = {}
    for e in ir['edges']:
        _need(e['label'] not in edges, 'INCOMPLETE_SOURCE', 'candidate.duplicate_edge', e['label'])
        _need(e['access_mask'] in (0, 1, 2, 3) and e['destination_mask'] & ~e['access_mask'] == 0, 'UNSUPPORTED_SEMANTICS', 'candidate.mask', e['label'])
        edges[e['label']] = e
    # mapping: exact identity key, or a pure split chain of the same way covering i0..i1
    chains = {}
    used = set()
    # Index by way once: an absent occurrence must not rescan the region.
    by_way = collections.defaultdict(list)
    for e in edges.values():
        by_way[e['way']].append(e)
    for lab, o in occ.items():
        if lab in edges:
            e = edges[lab]
            _need((e['way'], e['i0'], e['i1'], e['from'], e['to']) == (o['way'], o['i0'], o['i1'], o['from'], o['to']),
                  'INCOMPLETE_SOURCE', 'candidate.identity', lab)
            chains[lab] = (lab,)
            used.add(lab)
            continue
        step = 1 if o['i1'] > o['i0'] else -1
        parts = sorted((x for x in by_way.get(o['way'], ()) if x['label'] not in used and
                        min(o['i0'], o['i1']) <= min(x['i0'], x['i1']) and max(x['i0'], x['i1']) <= max(o['i0'], o['i1'])
                        and (x['i1'] - x['i0']) * step > 0), key=lambda x: x['i0'] * step)
        chain, pos, node = [], o['i0'], o['from']
        for x in parts:
            if x['i0'] == pos and x['from'] == node:
                chain.append(x['label']); pos, node = x['i1'], x['to']
        if not chain or pos != o['i1'] or node != o['to']:
            continue
        chains[lab] = tuple(chain)
        used.update(chain)
    for lab in edges:
        _need(lab in used, 'INCOMPLETE_SOURCE', 'candidate.unmapped_edge', lab)
    inner = collections.defaultdict(set)
    for lab, ch in chains.items():
        for a in ch[:-1]:
            inner[edges[a]['to']] |= set(ch)
    touching = collections.defaultdict(set)
    for e in edges.values():
        for n in (e['from'], e['to']):
            if n in inner:
                touching[n].add(e['label'])
    for n, allowed in inner.items():
        _need(touching[n] <= allowed, 'INCOMPLETE_SOURCE', 'candidate.split_unmappable', str(n))
    rules = collections.defaultdict(list)
    for r in ir['access_rules']:
        _need(r['edge'] in edges and 1 <= r['condition'] <= len(ir['conditions']), 'UNSUPPORTED_SEMANTICS', 'candidate.rule')
        rules[r['edge']].append((r['mask'], r['condition'], r['effect']))
    for g in ir['groups']:
        for p in g['patterns']:
            _need(all(l in edges for l in p), 'INCOMPLETE_SOURCE', 'candidate.group_edge')
            _need(all(edges[a]['to'] == edges[b]['from'] for a, b in zip(p, p[1:])), 'INCOMPLETE_SOURCE', 'candidate.pattern_noncontiguous')
    for c in ir['conditions']:
        _need(c['kind'] in (1, 2), 'UNSUPPORTED_SEMANTICS', 'candidate.condition')
    return {'edges': edges, 'chains': chains, 'rules': rules, 'groups': ir['groups'], 'conds': ir['conditions']}


def _split_exactness(cand, groups, variables):
    """A split chain is one source symbol only when position inside it cannot
    matter: every piece carries the same admissibility (masks, rules, road
    features) and no restriction pattern (candidate, source or any
    interpretation) names the split symbol or one of its pieces.  Otherwise
    starts/VIA/finish inside the symbol are not exactly representable."""
    split = {lab: ch for lab, ch in cand['chains'].items() if len(ch) > 1}
    if not split:
        return
    pieces = {u: lab for lab, ch in split.items() for u in ch}
    for lab, ch in split.items():
        sig = set()
        for u in ch:
            e = cand['edges'][u]
            sig.add((e['access_mask'], e['destination_mask'], e['road_class'], e['flags'] & 1, e['surface'],
                     tuple(sorted(tuple(r) for r in cand['rules'].get(u, [])))))
        _need(len(sig) == 1, 'UNSUPPORTED_SEMANTICS', 'candidate.split_unmappable', lab + ' heterogeneous pieces')
    for g in cand['groups']:
        for p in g['patterns']:
            _need(not any(u in pieces for u in p), 'UNSUPPORTED_SEMANTICS', 'candidate.split_unmappable', 'pattern on split piece')
    pats = [p for g in groups.values() for p in g['patterns']]
    for v in variables:
        for ps in v['effects'].values():
            pats += [q for x in ps if x['op'] == 'group' for q in x['group']['patterns']]
    for p in pats:
        _need(not any(l in split for l in p), 'UNSUPPORTED_SEMANTICS', 'candidate.split_unmappable', 'pattern on split symbol')


# ---------------------------------------------------------------- domain
def assignments(M, budget):
    vs = sorted(M['vars'], key=lambda v: v['id'])
    out = []
    for combo in itertools.product(*[v['domain'] for v in vs]):
        budget.charge('assignments')
        a = dict(zip([v['id'] for v in vs], combo))
        if all(tuple(a[x] for x in names) in allowed for names, allowed in M['corr']):
            out.append(a)
    if not out:
        raise NIBlock('INCOMPLETE_DOMAIN', 'domain.empty', 'no satisfying joint assignment (no vacuous proof)')
    return out


WITNESS_COVER = 'CONFLICT_WITNESS'


def joint_size(M, budget):
    """Size of the full joint domain, computed without enumerating it (one check per variable)."""
    n = 1
    for v in M['vars']:
        budget.charge('transition_checks')
        n *= len(v['domain'])
    return n


def witness_cover(M, budget):
    """AM01, joint domain over the assignment cap (section 6: no work beyond a cap).  The joint domain is never
    enumerated, so no universal outcome (PROVEN_NON_INTERFERENCE, COUNTEREXAMPLE) can be issued.  The one outcome
    still decidable inside the caps is existential: obligations of two members of the complete, independently
    checked domain that no candidate can meet together (NI27) conflict for the whole domain, since further
    interpretations never remove a conflict.  Only without correlation constraints (every combination of domain
    values is a member) and without SR-12 exclusions (the obligations of one assignment then depend on that
    assignment alone).  The joint size when the witness search applies, else None."""
    if M['corr'] or M['sr12_excluded']:
        return None
    n = joint_size(M, budget)
    return n if n > budget.caps['assignments'] else None


def credible_values(v):
    """The values of a variable a witness may use: its credible interpretations when the domain is a declared
    conservative superset (a conflict must be one of credible interpretations), else the whole domain."""
    cred = v.get('credible')
    return [x for x in v['domain'] if cred is None or x in cred]


def witness_stages(M):
    """Deterministic star around the base assignment (the first credible value of every variable, variables by
    id): stage k adds every other credible value of the k-th variable that has more than one, all other
    variables at the base."""
    vs = sorted(M['vars'], key=lambda v: v['id'])
    base = {v['id']: credible_values(v)[0] for v in vs}
    cur = [dict(base)]
    for v in vs:
        vals = credible_values(v)
        if len(vals) < 2:
            continue
        for val in vals[1:]:
            a = dict(base)
            a[v['id']] = val
            cur.append(a)
        yield list(cur)


def _decide(M, problem, budget):
    """The proof of the full joint domain, or (over the cap) the conflict witness search: CONFLICTING_OBLIGATIONS
    among the witness assignments, otherwise RESOURCE_LIMIT; never another outcome from a witness set."""
    n = witness_cover(M, budget)
    if n is None:
        return _prove(M, problem, budget)
    for stage in witness_stages(M):
        for _ in stage:
            budget.charge('assignments')        # every assignment considered, again in every stage
        res = _prove(M, problem, budget, assigns=stage, cover={'cover': WITNESS_COVER, 'joint_size': n})
        if res['status'] == 'CONFLICTING_OBLIGATIONS':
            return res
    raise NIBlock('RESOURCE_LIMIT', 'limit.assignments',
                  'joint domain of %d assignments over the cap %d: not enumerated; no conflict among the witness '
                  'assignments, no universal outcome' % (n, budget.caps['assignments']))


class _InterpretationOccurrences(Mapping):
    """Read-only view of the full immutable source inventory.

    Only rows affected by a substitution are retained as copies. Unchanged
    rows are normalized on access, with the same defaults and copy semantics
    as the former eager representation. No occurrence is filtered out.
    """
    def __init__(self, base):
        self._base = base
        self._patched = {}

    @staticmethod
    def _copy(o):
        return dict(o, access=dict(o['access']), rules=list(o.get('rules', [])),
                    physical=dict(o.get('physical', {})))

    def __len__(self):
        return len(self._base)

    def __iter__(self):
        return iter(self._base)

    def __getitem__(self, lab):
        if lab in self._patched:
            return self._patched[lab]
        return self._copy(self._base[lab])

    def edit(self, lab):
        if lab not in self._patched:
            self._patched[lab] = self._copy(self._base[lab])
        return self._patched[lab]


def interpret(M, a):
    """Source system of one assignment: full inventory with sparse patches, groups."""
    occ = _InterpretationOccurrences(M['occ'])
    groups = dict(M['groups'])
    for v in sorted(M['vars'], key=lambda v: v['id']):
        for p in v['effects'][a[v['id']]]:
            if p['op'] == 'mode':
                occ.edit(p['occ'])['access'][str(p['bit'])] = p['mode']
            elif p['op'] == 'rule':
                occ.edit(p['occ'])['rules'].append(list(p['rule']))
            elif p['op'] == 'physical':
                occ.edit(p['occ'])['physical'][p['key']] = p['value']
            elif p['op'] == 'group':
                groups[p['group']['id']] = p['group']
            elif p['op'] == 'drop_group':
                groups.pop(p['group'], None)
    return occ, groups


# ---------------------------------------------------------------- time classes
def time_classes(M, budget):
    """Window classes over the union of source and candidate condition
    boundaries.  Every feasible integer window [a,b) inside coverage with
    1 <= b-a <= 86400 belongs to exactly one class = set of elementary strata
    signatures it touches (strata i..j feasible iff ps[j]-ps[i+1]+2 <= W)."""
    lo, hi = M['pins']['coverage']
    sconds, cconds = M['conds'], M['cand']['conds']
    pts = {lo, hi}
    for c in sconds + cconds:
        if c['kind'] == 1:
            for a, b in c['intervals']:
                for x in (a, b):
                    if lo < x < hi:
                        pts.add(x)
    ps = sorted(pts)
    def sig(t):
        s = tuple(i + 1 for i, c in enumerate(sconds) if c['kind'] == 1 and any(a <= t < b for a, b in c['intervals']))
        k = tuple(i + 1 for i, c in enumerate(cconds) if c['kind'] == 1 and any(a <= t < b for a, b in c['intervals']))
        return (s, k)
    strata = [sig(x) for x in ps[:-1]]
    n = len(strata)
    seen = {}
    for i in range(n):
        acc = set()
        for j in range(i, n):
            if j > i and ps[j] - ps[i + 1] + 2 > WINDOW_MAX:
                break
            acc.add(strata[j])
            key = tuple(sorted(acc))
            if key not in seen:
                budget.charge('time_signatures')
                rep = (ps[i], ps[i] + 1) if i == j else (ps[i + 1] - 1, ps[j] + 1)
                seen[key] = rep
    return [{'sigs': k, 'rep': list(seen[k]), 'id': class_id(k)} for k in sorted(seen)]


def class_id(sigs):
    """Canonical window-class identifier shared by certificate and report serialization:
    digest of the set of (source, candidate) active dated-condition id sets it touches."""
    return sha(sorted([list(s), list(k)] for s, k in sigs))[:16]


def _mode(base, rules, conds, bit, sigs, side):
    res = 1
    rs = [r for r in rules if r[0] & bit]
    for s in sigs:
        known, unknown = [], []
        act = s[side]
        for _, cid, eff in rs:
            if conds[cid - 1]['kind'] == 2:
                if eff != 1:
                    unknown.append(eff)
            elif cid in act:
                known.append(eff)
        eff = min(known, key=RANK.get) if known else base
        res = min([res, eff, *unknown], key=RANK.get)
    return res


def _active(cid, conds, sigs, side):
    return cid == 0 or conds[cid - 1]['kind'] == 2 or any(cid in s[side] for s in sigs)


def _phys_closed(o, bit, envelope, conds, sigs):
    env = envelope[PROFILE_NAME[bit]]
    for k, v in o.get('physical', {}).items():
        if Decimal(v) < Decimal(env[k]):
            return True
    for k, v, cid in o.get('physical_conditional', []):
        if _active(cid, conds, sigs, 0) and Decimal(v) < Decimal(env[k]):
            return True
    return False


# ---------------------------------------------------------------- sides
class Side:
    """One deterministic transition system (a source interpretation or the
    candidate) for a fixed profile bit and window class."""
    def __init__(self, units, chains, groups, ctx_nodes, inside, exits):
        self.units = units        # unit label -> (from, to, mode, features)
        self.chains = chains      # symbol -> tuple of unit labels
        self.groups = groups      # list of (key, kind, patterns as tuples of unit labels)
        self.start = collections.defaultdict(list)
        for gi, (_, _, pats) in enumerate(groups):
            for f in sorted({p[0] for p in pats}):
                self.start[f].append(gi)
        self.out = collections.defaultdict(list)
        for s in sorted(inside):
            self.out[units[chains[s][0]][0]].append(s)
        self.exits = collections.defaultdict(list)
        for s in sorted(exits):
            self.exits[units[chains[s][0]][0]].append(s)

    def step_auto(self, st, u):
        out = set()
        for gi, act in st:
            _, kind, pats = self.groups[gi]
            if kind == 3 and not act:
                return None
            adv, done = [], False
            for i, n in act:
                if pats[i][n] == u:
                    if n + 1 == len(pats[i]):
                        done = True
                    else:
                        adv.append((i, n + 1))
            if kind == 1 and done:
                return None
            if kind in (2, 3) and not done and not adv:
                return None
            if kind == 2 and done:
                continue
            if kind == 3 and done:
                out.add((gi, ()))
            elif adv:
                out.add((gi, tuple(adv)))
        for gi in self.start.get(u, ()):
            _, kind, pats = self.groups[gi]
            hits = tuple((i, 1) for i, p in enumerate(pats) if p[0] == u and len(p) > 1)
            if kind == 3 and any(p == (u,) for p in pats):
                out.add((gi, ()))
            if hits:
                out.add((gi, hits))
        return tuple(sorted(out))

    def traverse(self, state, sym, sd, gd, masks):
        """Traverse one source symbol (all its units) under every leg mask in
        `masks` (VIA inside requires both).  Returns (node, auto, phase) or None."""
        node, st, ph = state
        for u in self.chains[sym]:
            fr, to, m, feat = self.units[u]
            if fr != node or m == 0 or any(feat & k for k in masks):
                return None
            if m == 2:
                if ph == 0 and sd:
                    nph = 0
                elif gd:
                    nph = 2
                else:
                    return None
            else:
                if ph == 2:
                    return None
                nph = 1
            st = self.step_auto(st, u)
            if st is None:
                return None
            node, ph = to, nph
        return node, st, ph


def group_key(g, conds):
    c = [0, []] if g['condition'] == 0 else [conds[g['condition'] - 1]['kind'], conds[g['condition'] - 1]['intervals']]
    return [g['relation'], g['kind'], g['mask'], c, sorted(g['patterns'])]


def build_side(kind, M, occ_i, groups_i, bit, tc, C, exits, entries=()):
    """kind 'T' (source interpretation) or 'C' (candidate).  Entry occurrences are
    units too (traversed only to start an entry context with its real history)."""
    units, chains, groups = {}, {}, []
    syms = sorted(set(C) | set(exits) | set(entries))
    if kind == 'T':
        conds = M['conds']
        for l in syms:
            o = occ_i[l]
            m = o['access'][str(bit)]
            m = 0 if _phys_closed(o, bit, M['envelope'], conds, tc['sigs']) else _mode(m, o['rules'], conds, bit, tc['sigs'], 0)
            units[l] = (o['from'], o['to'], m, road_features(o['road_class'], o.get('toll', False), o['surface']))
            chains[l] = (l,)
        for gid in sorted(groups_i):
            g = groups_i[gid]
            if g['mask'] & bit and _active(g['condition'], conds, tc['sigs'], 0) and any(x in units for p in g['patterns'] for x in p):
                groups.append((sha(group_key(g, conds)), g['kind'], tuple(sorted(tuple(p) for p in g['patterns']))))
    else:
        cd = M['cand']
        conds = cd['conds']
        for l in syms:
            ch = cd['chains'][l]
            chains[l] = ch
            for u in ch:
                e = cd['edges'][u]
                base = 0 if not e['access_mask'] & bit else 2 if e['destination_mask'] & bit else 1
                m = _mode(base, cd['rules'].get(u, []), conds, bit, tc['sigs'], 1)
                units[u] = (e['from'], e['to'], m, road_features(e['road_class'], bool(e['flags'] & 1), e['surface']))
        for g in cd['groups']:
            if g['mask'] & bit and _active(g['condition'], conds, tc['sigs'], 1) and any(x in units for p in g['patterns'] for x in p):
                groups.append((sha(group_key(g, conds)), g['kind'], tuple(sorted(tuple(p) for p in g['patterns']))))
    groups.sort()
    return Side(units, chains, groups, None, C, exits)


# ---------------------------------------------------------------- context / cut
def adjacency(M):
    by_node = collections.defaultdict(set)
    for l, o in M['occ'].items():
        by_node[o['from']].add(l); by_node[o['to']].add(l)
    return by_node


def all_groups(M):
    gs = [g['patterns'] for g in M['groups'].values()]
    for v in M['vars']:
        for ps in v['effects'].values():
            gs += [p['group']['patterns'] for p in ps if p['op'] == 'group']
    cand = []
    owner = {}
    for lab, chain in M['cand']['chains'].items():
        for u in chain:
            owner.setdefault(u, lab)
    for g in M['cand']['groups']:
        pats = []
        for p in g['patterns']:
            pats.append([owner[u] for u in p])
        cand.append(pats)
    return gs + cand


def close_context(M, C):
    C = set(C)
    gs = all_groups(M)
    grow = True
    while grow:
        grow = False
        for pats in gs:
            labs = {x for p in pats for x in p}
            if labs & C and not labs <= C:
                C |= labs; grow = True
    return C


def context_nodes(M, C):
    return {M['occ'][l]['from'] for l in C} | {M['occ'][l]['to'] for l in C}


def boundary(M, C):
    nodes = context_nodes(M, C)
    exits = sorted(l for l, o in M['occ'].items() if l not in C and o['from'] in nodes)
    entries = sorted(l for l, o in M['occ'].items() if l not in C and o['to'] in nodes)
    return nodes, exits, entries


def cut_violation(M, C, tcs, budget=None):
    """None if the outside of C is an exact identity summary, else a predicate.
    A pattern touching the context or its boundary (exit/entry: outside
    history at reentry) must lie inside C; every outside occurrence and every
    outside group must be semantically identical in candidate and source."""
    charge = (lambda: budget.charge('transition_checks')) if budget is not None else (lambda: None)
    nodes, exits, entries = boundary(M, C)
    edge = set(C) | set(exits) | set(entries)
    named = set().union(*(set(c.get('occurrences', ())) | set(c.get('targets', ())) for c in M['controls']))
    if not named <= C or any(l not in C for l, _ in M['sr12_excluded']):
        return 'boundary.obligation_outside'
    for pats in all_groups(M):
        charge()
        labs = {x for p in pats for x in p}
        if labs & edge and not labs <= C:
            return 'boundary.straddle'
    for v in M['vars']:
        for ps in v['effects'].values():
            for p in ps:
                charge()
                touched = {p['occ']} if 'occ' in p else ({x for pat in p['group']['patterns'] for x in pat} if p['op'] == 'group'
                                                        else {x for pat in M['groups'][p['group']]['patterns'] for x in pat})
                if touched - C:
                    return 'boundary.outside_varies'
    cd = M['cand']
    for l in sorted(l for l in M['occ'] if l not in C):
        charge()
        o = M['occ'][l]
        ch = cd['chains'].get(l)
        if ch != (l,):
            return 'boundary.outside_differs'
        e = cd['edges'][ch[0]]
        # Identity of hardAvoid features alone does not establish identity of
        # arbitrary runtime block geometry, snap/progress or distance.
        if ([tuple(p) for p in o['shape_e6']] != [tuple(p) for p in e['shape_e6']]
                or o['length_m'] != e['length_m']):
            return 'boundary.outside_differs'
        if road_features(o['road_class'], o.get('toll', False), o['surface']) != road_features(e['road_class'], bool(e['flags'] & 1), e['surface']):
            return 'boundary.outside_differs'
        for bit in (1, 2):
            sb = 0 if not e['access_mask'] & bit else 2 if e['destination_mask'] & bit else 1
            for tc in tcs:
                charge()
                ms = 0 if _phys_closed(o, bit, M['envelope'], M['conds'], tc['sigs']) else \
                    _mode(o['access'][str(bit)], o.get('rules', []), M['conds'], bit, tc['sigs'], 0)
                if ms != _mode(sb, cd['rules'].get(l, []), cd['conds'], bit, tc['sigs'], 1):
                    return 'boundary.outside_differs'
    owner = {u: lab for lab, ch in cd['chains'].items() for u in ch}
    src_out = sorted(sha(group_key(g, M['conds'])) for g in M['groups'].values()
                     if not {x for p in g['patterns'] for x in p} & set(C))
    cand_out = []
    for g in cd['groups']:
        pats = [[owner.get(u, '?' + u) for u in p] for p in g['patterns']]
        if not {x for p in pats for x in p} & set(C):
            cand_out.append(sha(group_key(dict(g, patterns=pats), cd['conds'])))
    if src_out != sorted(cand_out):
        return 'boundary.outside_differs'
    return None


def boundary_identity(M, l, tcs, charge=lambda: None):
    """An outside occurrence is an exact identity: one candidate edge of the same label with the same geometry,
    length, hard-avoid features and, per profile bit and time class, the same mode (the occurrence test of
    cut_violation, shared by the regional dependency fixpoint)."""
    cd = M['cand']
    o = M['occ'][l]
    ch = cd['chains'].get(l)
    if ch != (l,):
        return False
    e = cd['edges'][ch[0]]
    if [tuple(p) for p in o['shape_e6']] != [tuple(p) for p in e['shape_e6']] or o['length_m'] != e['length_m']:
        return False
    if road_features(o['road_class'], o.get('toll', False), o['surface']) != road_features(e['road_class'], bool(e['flags'] & 1), e['surface']):
        return False
    for bit in (1, 2):
        sb = 0 if not e['access_mask'] & bit else 2 if e['destination_mask'] & bit else 1
        for tc in tcs:
            charge()
            ms = 0 if _phys_closed(o, bit, M['envelope'], M['conds'], tc['sigs']) else \
                _mode(o['access'][str(bit)], o.get('rules', []), M['conds'], bit, tc['sigs'], 0)
            if ms != _mode(sb, cd['rules'].get(l, []), cd['conds'], bit, tc['sigs'], 1):
                return False
    return True


def variable_reach(M):
    """Occurrences each variable can change, joined over correlation components (a correlated variable
    is assigned jointly, so its effects belong to the same dependency)."""
    touched = {}
    for v in M['vars']:
        t = set()
        for ps in v['effects'].values():
            for p in ps:
                if 'occ' in p:
                    t.add(p['occ'])
                elif p['op'] == 'group':
                    t |= {x for pat in p['group']['patterns'] for x in pat}
                else:
                    t |= {x for pat in M['groups'][p['group']]['patterns'] for x in pat}
        touched[v['id']] = t
    parent = {v: v for v in touched}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for names, _ in M['corr']:
        for a, b in zip(names, names[1:]):
            parent[find(a)] = find(b)
    comp = collections.defaultdict(set)
    for v, t in touched.items():
        comp[find(v)] |= t
    return [comp[k] for k in sorted(comp)]


def exterior_closure(M, start, tcs, budget=None):
    """AM01 dependency fixpoint of a regional context: the least C containing start such that every
    restriction pattern (source, interpretation or candidate) touching C or its boundary lies in C, every
    occurrence a variable (correlation component) touching C or its boundary can change lies in C, and every
    boundary occurrence is an exact identity (boundary_identity).  Growth only by these source/candidate
    dependencies, never by radius, distance, cell or candidate reachability.  Returns C; the caller decides
    whether the nodes of C are complete."""
    charge = (lambda: budget.charge('transition_checks')) if budget is not None else (lambda: None)
    by_node = adjacency(M)
    pats = [{x for p in g for x in p} for g in all_groups(M)]
    reach = variable_reach(M)
    C = set(start)
    while True:
        nodes = context_nodes(M, C)
        B = {l for n in nodes for l in by_node[n]} - C
        rim = C | B
        grow = set()
        for labs in pats + reach:
            charge()
            if labs & rim and not labs <= C:
                grow |= labs
        for l in sorted(B - grow):
            charge()
            if not boundary_identity(M, l, tcs, charge):
                grow.add(l)
        grow -= C
        if not grow:
            return C
        C |= grow


def exterior_context(M, budget, tcs, max_edges=6000):
    """Context of an AM01 regional fragment: the declared context must contain every seed and obligation,
    be closed under exterior_closure, have only complete nodes, and the problem outside it must be exactly
    its boundary, an identity summary (cut_violation).  Beyond the boundary the exterior is bound to the
    accepted regional IR (EXTERIOR_SUMMARY).  Never COMPONENT or IDENTITY_OUTSIDE for a fragment."""
    ext = M['exterior']
    C = set(ext['context'])
    required, targets = control_sets(M)
    obligation = required | targets | {l for l, _ in M['sr12_excluded']} | set(M['scope']['seeds'])
    _need(obligation <= C, 'INCOMPLETE_BOUNDARY', 'boundary.obligation_outside')
    _need(len(C) <= max_edges, 'INCOMPLETE_BOUNDARY', 'boundary.budget', str(len(C)))
    _need(exterior_closure(M, C, tcs, budget) == C, 'INCOMPLETE_BOUNDARY', 'boundary.exterior_not_closed')
    nodes, exits, entries = boundary(M, C)
    _need(nodes <= set(ext['complete_nodes']), 'INCOMPLETE_BOUNDARY', 'boundary.fragment_incomplete',
          str(sorted(nodes - set(ext['complete_nodes']))[:5]))
    _need(set(M['occ']) - C <= set(exits) | set(entries), 'INCOMPLETE_BOUNDARY', 'boundary.exterior_extraneous')
    v = cut_violation(M, C, tcs, budget)
    _need(v is None, 'INCOMPLETE_BOUNDARY', v or '')
    return C, 'EXTERIOR_SUMMARY', None


def choose_context(M, budget, tcs, max_edges=6000):
    """Seeds -> hop closure -> identity check; expand until valid or the whole
    connected component is included (COMPONENT).  Radius never defines validity.
    An AM01 regional fragment has its own exterior cut (exterior_context)."""
    if M.get('exterior'):
        return exterior_context(M, budget, tcs, max_edges)
    required, targets = control_sets(M)
    obligation_edges = required | targets | {l for l, _ in M['sr12_excluded']}
    seeds = sorted(M['scope']['seeds'])
    _need(obligation_edges <= set(M['occ']), 'INCOMPLETE_DOMAIN', 'domain.seeds')
    by_node = adjacency(M)
    hops = int(M['context'].get('hops', 1))
    while True:
        nodes = set()
        for l in seeds:
            nodes |= {M['occ'][l]['from'], M['occ'][l]['to']}
        fr = set(nodes)
        for _ in range(hops):
            nx = set()
            for n in fr:
                for l in by_node[n]:
                    for x in (M['occ'][l]['from'], M['occ'][l]['to']):
                        if x not in nodes:
                            nx.add(x)
            nodes |= nx; fr = nx
        C = {l for l, o in M['occ'].items() if o['from'] in nodes and o['to'] in nodes} | set(seeds)
        C = close_context(M, C)
        if len(C) > max_edges:
            raise NIBlock('INCOMPLETE_BOUNDARY', 'boundary.budget', str(len(C)))
        nodes, exits, entries = boundary(M, C)
        if not exits and not entries:
            _need(obligation_edges <= C, 'INCOMPLETE_BOUNDARY', 'boundary.obligation_outside')
            return C, 'COMPONENT', hops
        v = cut_violation(M, C, tcs, budget)
        if v is None:
            return C, 'IDENTITY_OUTSIDE', hops
        if not fr:
            raise NIBlock('INCOMPLETE_BOUNDARY', v)
        hops = max(1, hops * 2)


# ---------------------------------------------------------------- query classes
def mask_classes(M, C, exits, entries=()):
    F = 0
    for l in sorted(set(C) | set(exits) | set(entries)):
        o = M['occ'][l]
        F |= road_features(o['road_class'], o.get('toll', False), o['surface'])
        for u in M['cand']['chains'][l]:
            e = M['cand']['edges'][u]
            F |= road_features(e['road_class'], bool(e['flags'] & 1), e['surface'])
    return sorted({m & F for m in range(16)})


START_PHASES = ((0, True), (1, False))             # GRAPH2 route start: start_dest -> 0, else 1
ENTRY_PHASES = ((0, True), (1, False), (2, False))  # arrival from outside: destination prefix, ordinary, terminal suffix


def contexts(M, C, nodes, entries):
    """Initial contexts derived from source topology only (never from candidate
    reachability), NI-AUD-05.  A route start (at a context node or snapped on a
    context occurrence) has empty maneuver history and phase 0 with start_dest
    or 1 without it.  A route arriving from outside enters through a real entry
    occurrence with each phase it can carry (0, 1, 2); the entry is traversed by
    the side's own restriction automaton, so the maneuver history, the leg mask
    admissibility and the last occurrence are those of that traversal, never an
    assumed empty state.  (kind, anchor, phase, sd)."""
    out = []
    for n in sorted(nodes):
        for ph, sd in START_PHASES:
            out.append(('n', n, ph, sd))
    for l in sorted(C):
        for ph, sd in START_PHASES:
            out.append(('i', l, ph, sd))
    for l in sorted(entries):
        for ph, sd in ENTRY_PHASES:
            out.append(('e', l, ph, sd))
    return out


# ---------------------------------------------------------------- product search
class Product:
    """Product transitions of one side for a query (bit, window, gd).  State:
    (node, auto, phase, leg, last).  Events as in the module docstring."""
    def __init__(self, side, masks, gd, budget):
        self.s, self.masks, self.gd, self.budget = side, masks, gd, budget

    def moves(self, st):
        """Yield (event, successor or None for sink).  Charges every attempted check."""
        node, auto, ph, sd, leg, last = st
        res = []
        for l in self.s.out.get(node, ()):
            self.budget.charge('transition_checks')
            r = self.s.traverse((node, auto, ph), l, sd, self.gd, (leg,))
            if r is not None:
                res.append((('o', l), (r[0], r[1], r[2], sd, leg, l)))
            for m in self.masks:            # a VIA may keep the leg class (location obligation)
                self.budget.charge('transition_checks')
                r2 = self.s.traverse((node, auto, ph), l, sd, self.gd, (leg, m))
                if r2 is not None:
                    res.append((('vi', l, m), (r2[0], r2[1], r2[2], sd, m, l)))
        for x in self.s.exits.get(node, ()):
            self.budget.charge('transition_checks')
            r = self.s.traverse((node, auto, ph), x, sd, self.gd, (leg,))
            if r is not None:
                res.append((('x', x, r[2]), None))
        if last is not None:
            res.append((('f', last, ph), None))       # terminal event with its rights (phase)
            for m in self.masks:
                res.append((('v', last, m), (node, auto, ph, sd, m, last)))
        return res

    def start_states(self, x, m0):
        kind, a, ph, sd = x
        if kind == 'n':
            return [(a, (), ph, sd, m0, None)]
        if kind == 'e' and ph == 2 and not self.gd:
            return []
        fr = self.s.units[self.s.chains[a][0]][0]
        self.budget.charge('transition_checks')
        r = self.s.traverse((fr, (), ph), a, sd, self.gd, (m0,))
        return [] if r is None else [(r[0], r[1], r[2], sd, m0, a)]


def skey(ev):
    """S compares acceptance of the terminal event, not the internal phase it carries."""
    return ev[:2] if ev[0] == 'f' else ev


def _bfs_prefix(PC, PT, inits, budget):
    """S: synchronous inclusion C <= T (prefix and accept).  Returns witness."""
    seen = set()
    q = collections.deque()
    for x, m0 in inits:
        cs, ts = PC.start_states(x, m0), PT.start_states(x, m0)
        if cs and not ts:
            return {'context': list(x), 'mask': m0, 'word': [['start'] + list(x[1:2])]}
        for c in cs:
            pair = (c, ts[0])
            if pair not in seen:
                budget.charge('product_states'); seen.add(pair); q.append((pair, [['start', x[1]]], x, m0))
    while q:
        (c, t), word, x, m0 = q.popleft()
        tm = {}
        for ev, nt in PT.moves(t):
            tm[skey(ev)] = nt
        for ev, nc in PC.moves(c):
            if skey(ev) not in tm:
                return {'context': list(x), 'mask': m0, 'word': word + [list(ev)]}
            if nc is not None:
                pair = (nc, tm[skey(ev)])
                if pair not in seen:
                    budget.charge('product_states'); seen.add(pair); q.append((pair, word + [list(ev)], x, m0))
    return None


def _closure(P, states, proj, prune, budget):
    """Silent closure of a set of product states (non-projected events)."""
    out = set(states)
    stack = list(states)
    while stack:
        s = stack.pop()
        for ev, ns in P.moves(s):
            if ns is None or proj(ev):
                continue
            if ns not in out:
                budget.charge('product_states')
                out.add(ns); stack.append(ns)
    return frozenset(out)


def _proj_step(P, states, ev, proj, prune, dom, budget):
    nxt, acc = set(), False
    for s in states:
        for e2, ns in P.moves(s):
            if proj(e2) and e2 == ev:               # exact: no phase dominance (NI-AUD-05)
                acc = True
                if ns is not None:
                    nxt.add(ns)
    return acc, nxt


def projected_inclusion(PT, PC, inits, proj, prune, dom, budget):
    """pi(P(T)) <= pi(P(C)) on prefix-closed projected languages, from every
    initial context.  Pairs (T state, closure set of C states)."""
    seen = set()
    q = collections.deque()
    for x, m0 in inits:
        if prune(('s', x[0], x[1])):
            continue              # start on an SR-12-excluded occurrence is not an obligation context (SR-12)
        ts, cs = PT.start_states(x, m0), PC.start_states(x, m0)
        if not ts:
            continue
        cc = _closure(PC, cs, proj, prune, budget)
        pair = (ts[0], cc)
        if pair not in seen:
            budget.charge('product_states'); seen.add(pair); q.append((pair, [['start', x[1]]], [], x, m0))
    while q:
        (t, cc), word, pw, x, m0 = q.popleft()
        for ev, nt in PT.moves(t):
            if prune(ev):
                continue
            if not proj(ev):
                if nt is not None:
                    pair = (nt, cc)
                    if pair not in seen:
                        budget.charge('product_states'); seen.add(pair); q.append((pair, word + [list(ev)], pw, x, m0))
                continue
            acc, nxt = _proj_step(PC, cc, ev, proj, prune, dom, budget)
            if not acc:
                return {'context': list(x), 'mask': m0, 'word': word + [list(ev)], 'projected': pw + [list(ev)]}
            if nt is not None:
                ncc = _closure(PC, nxt, proj, prune, budget)
                pair = (nt, ncc)
                if pair not in seen:
                    budget.charge('product_states'); seen.add(pair); q.append((pair, word + [list(ev)], pw + [list(ev)], x, m0))
    return None


def _reach_within(P, starts, target_word, allowed, proj, dom, budget):
    """Can P produce the projected word using only symbols in `allowed` (None = all)?
    Returns the final state set or None."""
    cur = set(starts)
    def ok(ev):
        return allowed is None or ev[0] in ('f', 'v') or ev[1] in allowed
    for ev in target_word:
        stack, clo = list(cur), set(cur)
        while stack:
            s = stack.pop()
            for e2, ns in P.moves(s):
                if ns is None or proj(e2) or not ok(e2):
                    continue
                if ns not in clo:
                    budget.charge('product_states'); clo.add(ns); stack.append(ns)
        nxt, hit = set(), False
        for s in clo:
            for e2, ns in P.moves(s):
                if not ok(e2):
                    continue
                if e2 == ev:
                    hit = True
                    if ns is not None:
                        nxt.add(ns)
        if not hit:
            return None
        cur = nxt
    return cur


SINK = ('f', 'x')


def block_superset(PT, PC, inits, proj, prune, dom, budget, sync_pairs=None):
    """Arbitrary runtime block stretches as a conservative superset of joint
    masks (all subsets of directed occurrences; per-symbol geometry identity
    proven by the caller, so the joint mask is diagonal and S is monotone).
    E/K: walk the synchronous product; at every stuck point (T takes e, C
    cannot) enumerate the simple T suffixes up to the first projected event.
    A suffix that returns to the stuck T state is loop-removable.  For every
    other suffix C must produce the same projected event from its stuck state
    using only the suffix symbols and must either end in a sink event or in a
    pair already covered by the synchronous walk.  A failure is re-checked as
    a genuine superset counterexample (block = complement of prefix+suffix
    symbols); if C succeeds there the case is not decided -> INCOMPLETE_DOMAIN."""
    seen = set()
    q = collections.deque()
    for x, m0 in inits:
        if prune(('s', x[0], x[1])):
            continue
        ts, cs = PT.start_states(x, m0), PC.start_states(x, m0)
        if ts and cs:
            pair = (ts[0], cs[0])
            if pair not in seen:
                budget.charge('product_states'); seen.add(pair); q.append((pair, x, m0, [['start', x[1]]], [], frozenset()))
    stuck = []
    while q:
        (t, c), x, m0, word, pw, used0 = q.popleft()
        cm = {}
        for ev, nc in PC.moves(c):
            cm[ev] = nc
        for ev, nt in PT.moves(t):
            if prune(ev):
                continue
            sym = frozenset([ev[1]]) if ev[0] in ('o', 'vi', 'x') else frozenset()
            if ev in cm:
                if nt is not None and cm[ev] is not None:
                    pair = (nt, cm[ev])
                    if pair not in seen:
                        budget.charge('product_states'); seen.add(pair)
                        q.append((pair, x, m0, word + [list(ev)], pw + ([list(ev)] if proj(ev) else []), used0 | sym))
                continue
            stuck.append((t, c, ev, nt, x, m0, word, pw, used0))
    for t, c, ev, nt, x, m0, word, pw, used0 in stuck:
        branches = []
        if proj(ev):
            branches.append(((ev,), frozenset([ev[1]]) if ev[0] in ('o', 'vi', 'x') else frozenset(), nt, word + [list(ev)]))
        elif nt is not None:
            stack = [(nt, frozenset([ev[1]]) if ev[0] in ('o', 'vi', 'x') else frozenset(), frozenset([t, nt]), word + [list(ev)])]
            while stack:
                s, used, path, w2 = stack.pop()
                for e2, ns in PT.moves(s):
                    if prune(e2):
                        continue
                    u2 = used | ({e2[1]} if e2[0] in ('o', 'vi', 'x') else set())
                    if proj(e2):
                        branches.append(((e2,), u2, ns, w2 + [list(e2)]))
                        continue
                    if ns is None or ns in path:
                        continue          # loop back to the stuck state or a cycle: removable
                    budget.charge('product_states')
                    stack.append((ns, u2, path | {ns}, w2 + [list(e2)]))
        for pev, used, t_after, w_full in branches:
            got = _reach_within(PC, [c], list(pev), set(used), proj, dom, budget)
            if got is not None:
                if pev[0][0] in SINK or t_after is None:
                    continue
                if any((t_after, cs) in seen for cs in got):
                    continue
                raise NIBlock('INCOMPLETE_DOMAIN', 'block.superset_undecided', 'continuation after non-sink event at stuck point')
            allowed = set(used) | set(used0)
            starts = PC.start_states(x, m0)
            full = [tuple(e) for e in pw] + list(pev)
            if _reach_within(PC, starts, full, allowed, proj, dom, budget) is None:
                return {'context': list(x), 'mask': m0, 'word': w_full, 'projected': [list(e) for e in full],
                        'block_complement_of': sorted(allowed)}
            raise NIBlock('INCOMPLETE_DOMAIN', 'block.superset_undecided', 'stuck suffix reproducible only with prefix symbols')
    return None


# ---------------------------------------------------------------- proof
def uncertain_set(sides_T, C):
    """Occurrences whose admissibility differs across assignments for this
    profile and time class.  Uncertainty alone never removes an obligation
    (NI-AUD-05): only an independently verified SR-12 exclusion of the same
    (occurrence, profile) does, and only where the occurrence is uncertain."""
    out = set()
    for l in C:
        modes = {S.units[l][2] for S in sides_T}
        if len(modes) > 1:
            out.add(l)
    return out


def control_sets(M):
    occs, targets = set(), set()
    for c in M['controls']:
        occs |= set(c.get('occurrences', []))
        targets |= set(c.get('targets', []))
    return occs, targets


def side_identity(side, budget):
    """Canonical identity of one side's transition system (its units, symbol chains and active groups): two
    sides with the same identity have the same product for every query.  Charged per element hashed."""
    budget.charge('transition_checks', len(side.units) + len(side.chains) + len(side.groups) + 1)
    return sha([sorted([k, list(v)] for k, v in side.units.items()), sorted([k, list(v)] for k, v in side.chains.items()),
                [[g[0], g[1], [list(p) for p in g[2]]] for g in side.groups]])


def state_digest(P, inits, budget):
    """Canonical digest of the reachable product of one side (all contexts)."""
    seen = set()
    stack = []
    for x, m0 in inits:
        for s in P.start_states(x, m0):
            if s not in seen:
                seen.add(s); stack.append(s)
    trans = 0
    while stack:
        s = stack.pop()
        for ev, ns in P.moves(s):
            trans += 1
            if ns is not None and ns not in seen:
                budget.charge('product_states'); seen.add(ns); stack.append(ns)
    return len(seen), trans


EVIDENCE_SCHEMA = 'map-sr12-ni-sr12-evidence/1'


def check_sr12_evidence(problem, M, evidence):
    """A declared SR-12 exclusion needs the independently verified SR-12 evidence record of the same
    report, cluster and source; otherwise no obligation may be dropped (NI-AUD-05)."""
    if not M['sr12_excluded']:
        return
    sr = M['sr12']
    _need(isinstance(evidence, dict) and evidence.get('schema') == EVIDENCE_SCHEMA and evidence.get('verdict') == 'PASS',
          'INCOMPLETE_SOURCE', 'sr12.unverified', 'no verified SR-12 evidence')
    _need((evidence.get('report_sha256'), evidence.get('cluster'), evidence.get('source_sha256')) ==
          (sr.get('report_sha256'), sr.get('cluster'), sha(problem['source'])), 'INCOMPLETE_SOURCE', 'sr12.unverified', 'evidence binding')
    have = {tuple(x) for x in evidence.get('uncertain', []) if isinstance(x, list) and len(x) == 2}
    _need(M['sr12_excluded'] <= have, 'INCOMPLETE_SOURCE', 'sr12.unverified', 'exclusion not in the verified SR-12 uncertainty')


SCOPE_IDENTITY = ('id', 'control', 'parent', 'seeds')


def body_key(problem, pins, envelope, sr12_evidence, budget):
    """AM01: identity of everything a proof outcome depends on, i.e. the problem without its scope identity
    (id, control, parent; the seeds too when the problem declares its context, a regional fragment: otherwise the
    seeds choose the context), the caller pins, the envelope and the SR-12 evidence.  Two scopes of one cluster
    with the same key have the same proof; only the scope-bound checks are repeated.  Charged per serialized
    element."""
    drop = SCOPE_IDENTITY if problem.get('exterior') else SCOPE_IDENTITY[:3]
    body = dict(problem, scope={k: v for k, v in (problem.get('scope') or {}).items() if k not in drop})
    src, cand = problem.get('source') or {}, problem.get('candidate') or {}
    budget.charge('transition_checks', 1 + sum(len(src.get(k) or ()) for k in ('nodes', 'ways', 'relations', 'occurrences', 'groups',
                                                                              'variables', 'conditions')) +
                  sum(len(cand.get(k) or ()) for k in ('edges', 'access_rules', 'groups', 'conditions')))
    return sha([body, pins, envelope, sr12_evidence])


def _reuse(res, M, budget):
    """The proof of an identical body for this scope: its own context check (seeds and obligations inside
    the declared context, the cut re-validated on this scope) and its own control/parent; nothing else of
    the outcome can depend on the scope identity."""
    tcs = time_classes(M, budget)
    C, cut, hops = choose_context(M, budget, tcs)
    _need(sorted(C) == res['context']['edges'] and cut == res['context']['cut'], 'INVALID_CERTIFICATE', 'cert.reuse_context')
    out = copy.deepcopy(res)
    out['control'], out['parent'] = M['scope'].get('control'), M['scope'].get('parent')
    return out


def prove(problem, pins, envelope, caps=None, budget=None, sr12_evidence=None, reuse=None):
    """Return a certificate proposal (dict).  Never raises for semantic outcomes.
    reuse: the calling cluster account's own map of proofs by body_key (AM01; never shared across clusters)."""
    budget = budget or Budget(caps)
    cert = {'schema': SCHEMA_CERT, 'spec_revision': SPEC_REVISION, 'spec_sha256': SPEC_SHA256,
            'problem_sha256': sha(problem), 'scope': problem.get('scope'), 'binary': 'NOT_RUN'}
    try:
        M = load(problem, pins, envelope)
        check_sr12_evidence(problem, M, sr12_evidence)
        key = body_key(problem, pins, envelope, sr12_evidence, budget) if reuse is not None else None
        if key is not None and key in reuse:
            res = _reuse(reuse[key], M, budget)
        else:
            res = _decide(M, problem, budget)
            if key is not None:
                reuse[key] = copy.deepcopy(res)
        budget.wall('after the proof')          # the result counts only with a valid wall (NI-CLOSURE-02)
        cert.update(res)
    except NIBlock as b:
        cert.update({'status': b.status, 'predicate': b.predicate, 'detail': b.detail, 'witness': b.witness})
    cert['counters'] = dict(budget.n)
    cert['limits'] = {k: budget.caps[k] for k in CAPS}
    cert['release'] = 'RELEASE_BLOCKER'
    cert['semantic_sha256'] = sha({k: v for k, v in cert.items() if k not in ('counters', 'limits', 'semantic_sha256', 'timing')})
    return cert


def dependency_manifest(M, C, exits, entries):
    """Every input the proof relied on: the context, its boundary and (identity
    summary) the whole outside, all relations, conditions, variables, pins."""
    occ = sorted(M['occ'])
    ways = sorted({M['occ'][l]['way'] for l in occ})
    deps = [['occurrence', l, sha(M['occ'][l])] for l in occ]
    deps += [['group', g, sha(M['groups'][g])] for g in sorted(M['groups'])]
    deps += [['condition', str(i + 1), sha(c)] for i, c in enumerate(M['conds'])]
    deps += [['variable', v['id'], sha(v)] for v in sorted(M['vars'], key=lambda v: v['id'])]
    deps += [['correlations', 'all', sha(sorted([list(n), sorted(list(t) for t in a)] for n, a in M['corr']))]]
    deps += [['way', str(w), sha(M['ways'][w])] for w in ways]
    deps += [['relation', str(r), sha(M['rels'][r])] for r in sorted(M['rels'])]
    deps += [['candidate', 'fragment', sha({'edges': M['cand']['edges'], 'rules': {k: sorted(v) for k, v in M['cand']['rules'].items()},
                                            'groups': M['cand']['groups'], 'conds': M['cand']['conds']})]]
    deps += [['controls', 'all', sha(M['controls'])]]
    deps += [['pin', k, sha(M['pins'][k])] for k in PINS]
    if M.get('exterior'):
        deps += [['exterior', 'binding', sha(M['exterior'])]]
    return sorted(deps)


def _prove(M, problem, budget, assigns=None, cover=None):
    """cover: the witness cover of an over-cap joint domain (_decide); assigns are then the witness assignments
    and the block predicate (relevant to a proof only) is not run."""
    tcs = time_classes(M, budget)
    C, cut, hops = choose_context(M, budget, tcs)
    nodes, exits, entries = boundary(M, C)
    for l in sorted(C) + exits + entries:
        _need(l in M['cand']['chains'], 'INCOMPLETE_SOURCE', 'candidate.inventory_missing', l)
    assigns = assignments(M, budget) if assigns is None else assigns
    masks = mask_classes(M, C, exits, entries)
    ctxs = contexts(M, C, nodes, entries)
    ctl_occ, ctl_tgt = control_sets(M)
    interps = [interpret(M, a) for a in assigns]

    def conflicting(fs, ks):
        # one place for the other interpretations' sides: the same context, exits AND entries as the queries (an
        # E/K witness may start at an entry context of the exterior, review finding R1-F3)
        return _conflict(fs, ks, M, interps, C, exits, entries, tcs, masks, budget)
    res = {'S': 'PASS', 'E': 'PASS', 'K': 'PASS', 'B': 'PASS'}
    witness, failures = None, []
    nstates, ntrans = 0, 0
    pgroups = {}        # (profile, time class id, goal rights, assignment) -> (required, missing) of the outcome (shared, never copied)
    qcount = 0
    keeps = {}
    geometry_ok = all(len(M['cand']['chains'][l]) == 1 and
                      [list(p) for p in M['cand']['edges'][M['cand']['chains'][l][0]]['shape_e6']] == [list(p) for p in M['occ'][l]['shape_e6']]
                      for l in sorted(set(C) | set(exits) | set(entries)))
    unc_seen = set()
    incident = collections.defaultdict(set)
    for l in set(C) | set(exits) | set(entries):
        incident[M['occ'][l]['from']].add(l)
        incident[M['occ'][l]['to']].add(l)
    stop = False        # witness cover: the first conflict in the canonical query order decides (existential)
    for bit in PROFILES:
        for ti, tc in enumerate(tcs):
            sides_T = [build_side('T', M, o, g, bit, tc, C, exits, entries) for o, g in interps]
            sideC = build_side('C', M, None, None, bit, tc, C, exits, entries)
            # AM01: assignments whose source sides are identical transition systems for this profile and window
            # class (e.g. a barrier state of the other profile) give identical query outcomes; each query is still
            # resolved, the outcome of an identical side is replayed exactly, never re-searched
            side_ids = [side_identity(ST, budget) for ST in sides_T]
            unc = uncertain_set(sides_T, C)
            unc_seen |= {(l, bit) for l in unc}
            excl = {l for l in unc if (l, bit) in M['sr12_excluded']}
            # a node whose every incident occurrence is SR-12-excluded lies only on excluded occurrences:
            # a route starting there starts on an excluded occurrence (SR-12 starts: certain edges only)
            iso = {n for n, ls in incident.items() if ls <= excl}
            public = {l for l in C if M['occ'][l].get('public', True)}
            def prune(ev, excl=excl, iso=iso):
                if ev[0] == 's':
                    return (ev[1] == 'i' and ev[2] in excl) or (ev[1] == 'n' and ev[2] in iso)
                return ev[0] in ('v', 'vi', 'f') and ev[1] in excl
            def projE(ev, excl=excl, public=public):
                return ev[0] in ('v', 'vi') or (ev[0] == 'f' and ev[1] in public and ev[1] not in excl)
            def projK(ev, excl=excl):
                return ev[0] in ('v', 'vi', 'x') or (ev[0] == 'o' and ev[1] in ctl_occ and ev[1] not in excl) or \
                    (ev[0] == 'f' and ev[1] in ctl_tgt and ev[1] not in excl)
            for gd in (False, True):
                inits = [(x, m0) for x in ctxs for m0 in masks if not (x[2] == 2 and not gd)]
                PC = Product(sideC, masks, gd, budget)
                n, t = state_digest(PC, inits, budget)
                nstates += n; ntrans += t
                outcome = {}
                for ai, ST in enumerate(sides_T):
                    qcount += 1
                    nf0 = len(failures)
                    qid = {'profile': bit, 'time_class': ti, 'goal_rights': gd, 'assignment': ai}
                    o = outcome.get(side_ids[ai])
                    if o is None:
                        PT = Product(ST, masks, gd, budget)
                        o = {'digest': state_digest(PT, inits, budget),
                             'S': _bfs_prefix(PC, PT, inits, budget),
                             'E': projected_inclusion(PT, PC, inits, projE, prune, False, budget),
                             'K': projected_inclusion(PT, PC, inits, projK, prune, True, budget),
                             'pairs': endpoint_pairs(PT, PC, inits, projE, prune, budget), 'PT': PT}
                        outcome[side_ids[ai]] = o
                    n, t = o['digest']
                    nstates += n; ntrans += t
                    if o['S']:
                        res['S'] = 'FAIL'; failures.append(('S', qid, o['S']))
                    if o['E']:
                        res['E'] = 'FAIL'; failures.append(('E', qid, o['E'])); keeps[len(failures) - 1] = projE
                    if o['K']:
                        res['K'] = 'FAIL'; failures.append(('K', qid, o['K'])); keeps[len(failures) - 1] = projK
                    rq, ms = o['pairs']
                    add_pair_group(pgroups, (bit, tc['id'], gd, ai), rq, ms)
                    if cover is None and res['S'] == 'PASS' and res['E'] == 'PASS' and res['K'] == 'PASS':
                        if not geometry_ok:
                            raise NIBlock('INCOMPLETE_DOMAIN', 'block.geometry_mismatch', 'block abstraction needs identical directed geometry')
                        if 'B' not in o:
                            o['B'] = block_superset(o['PT'], PC, inits, lambda ev: projE(ev) or projK(ev), prune, True, budget)
                        if o['B']:
                            res['B'] = 'FAIL'; failures.append(('B', qid, o['B']))
                    if cover is not None and len(failures) > nf0 and \
                            conflicting(failures[nf0:], {i - nf0: kp for i, kp in keeps.items() if i >= nf0}):
                        stop = True
                        break
                if stop:
                    break
            if stop:
                break
        if stop:
            break
    # NI-AUD-01: the executed query domain must be the full mandatory product, never a declared subset (a witness
    # cover issues no universal outcome: its executed queries are the canonical prefix up to the first conflict)
    _need(qcount > 0 and (stop or qcount == len(PROFILES) * len(tcs) * 2 * len(assigns)), 'INCOMPLETE_DOMAIN', 'domain.query_count',
          f'{qcount} queries for {len(PROFILES)}x{len(tcs)}x2x{len(assigns)}')
    _need(masks and masks[0] == 0 and ctxs, 'INCOMPLETE_DOMAIN', 'domain.contexts')
    # an SR-12 exclusion of a certain occurrence would remove a real obligation
    for l, bit in sorted(M['sr12_excluded']):
        _need((l, bit) in unc_seen, 'INCOMPLETE_SOURCE', 'sr12.exclusion_not_uncertain', f'{l}/{bit}')
    status, predicate = 'PROVEN_NON_INTERFERENCE', None
    if failures:
        kinds = {f[0] for f in failures}
        first = failures[0]
        predicate = first[0] + {'S': '.safety', 'E': '.endpoint', 'K': '.continuation', 'B': '.block_superset'}[first[0]]
        status = 'COUNTEREXAMPLE'
        if conflicting(failures, keeps):
            status = 'CONFLICTING_OBLIGATIONS'
        witness = {'kind': first[0], 'query': first[1], **first[2]}
    domain = {'variables': sorted([v['id'], v['domain']] for v in M['vars']), 'assignments': [sorted(a.items()) for a in assigns],
              'assignments_sha256': sha([sorted(a.items()) for a in assigns])}
    if cover is not None:
        res['B'] = 'NOT_RUN'
        domain.update(cover)
    return {'status': status, 'predicate': predicate, 'witness': witness,
            'results': res,
            'context': {'edges': sorted(C), 'cut': cut, 'hops': hops, 'exits': exits, 'entries': entries, 'nodes': len(nodes)},
            'domain': domain,
            'queries': {'profiles': list(PROFILES), 'time_classes': len(tcs),
                        'time_class_reps': [t['rep'] for t in tcs],
                        'time_classes_sha256': sha(tcs), 'mask_classes': masks, 'goal_rights': [False, True], 'query_count': qcount},
            'contexts_sha256': sha(ctxs), 'contexts': len(ctxs),
            'sr12': {'excluded': sorted([l, b] for l, b in M['sr12_excluded']), 'uncertain': sorted([l, b] for l, b in unc_seen),
                     'cluster': M['sr12'].get('cluster'), 'report_sha256': M['sr12'].get('report_sha256')},
            'product': {'states': nstates, 'transitions': ntrans},
            'pairs': pair_report(pgroups),
            'control': M['scope'].get('control'), 'parent': M['scope'].get('parent'),
            'dependencies_sha256': sha(dependency_manifest(M, C, exits, entries)),
            'identity': {'source_sha256': sha(problem['source']), 'candidate_sha256': sha(problem['candidate']),
                         'controls_sha256': sha(M['controls']), 'pins': M['pins']}}


def _finishes(P, starts, budget):
    """Finish occurrences reachable from the start states through moves that the E projection
    hides (ordinary 'o' traversals; every VIA event is projected), i.e. the length-one E words."""
    seen, stack, out = set(starts), list(starts), set()
    while stack:
        s = stack.pop()
        for ev, ns in P.moves(s):
            if ev[0] == 'f':
                out.add((ev[1], ev[2]))
            elif ev[0] == 'o' and ns is not None and ns not in seen:
                budget.charge('product_states'); seen.add(ns); stack.append(ns)
    return out


def endpoint_pairs(PT, PC, inits, projE, prune, budget):
    """Section 4 step 4 report: (context, leg mask, finish occurrence) pairs required by the source
    interpretation (certain public finishes reachable in T) and those the candidate misses.  A pair is
    the length-one E word [f l] from (context, leg mask), so every missing pair is an E counterexample;
    E words through a VIA are checked by the word-level inclusion, which this report never replaces."""
    req, miss = set(), set()
    for x, m0 in inits:
        if prune(('s', x[0], x[1])):
            continue
        ft = {f for f in _finishes(PT, PT.start_states(x, m0), budget) if projE(('f',) + f)}
        if not ft:
            continue
        fc = _finishes(PC, PC.start_states(x, m0), budget)
        for f in ft:
            k = (x, m0, f)
            req.add(k)
            if f not in fc:
                miss.add(k)
    return req, miss


def pair_key(k):
    """profile|time class|goal rights|assignment|context|leg mask|finish occurrence:end phase (NI-AUD-05)."""
    bit, ti, gd, ai, x, m0, (l, ph) = k
    return '%d|%s|%d|%d|%s:%s:%d:%d|%d|%s:%d' % (bit, ti, int(gd), ai, x[0], x[1], x[2], int(x[3]), m0, l, ph)


def add_pair_group(groups, g, rq, ms):
    """The pairs of one query group (the outcome's own sets, shared, never copied).  A group named twice (two time classes of
    one id) is the union of both, as the single set of keys it always was."""
    if g in groups:
        rq, ms = groups[g][0] | rq, groups[g][1] | ms
    groups[g] = (rq, ms)


def pair_head(g):
    """The leading text of every key of one query group: profile|time class|goal rights|assignment|."""
    bit, ti, gd, ai = g
    return '%d|%s|%d|%d|' % (bit, ti, int(gd), ai)


def _pair_report_plain(groups):
    """The report by its definition: every key of every group built, sorted and hashed as one list."""
    req = {g + k for g, (rq, ms) in groups.items() for k in rq}
    miss = {g + k for g, (rq, ms) in groups.items() for k in ms}
    return {'required': len(req), 'reachable': len(req) - len(miss), 'missing': sorted(pair_key(k) for k in miss),
            'required_sha256': sha(sorted(pair_key(k) for k in req))}


def pair_report(groups):
    """Section 4 step 4 pair report (NI-AUD-05): required / reachable counts, the sorted missing keys and the SHA-256 of the
    canonical JSON of the sorted required keys.  groups: {(profile, time class id, goal rights, assignment): (required,
    missing)}, each a set of (context, leg mask, finish) of that query group.  The keys of one group share its head
    text, so when no head is the prefix of another the sorted order of all keys is the sorted order of the heads and then
    of the keys of each group: one group at a time is built, hashed and dropped, never the list of all keys.  The
    result is the one of _pair_report_plain, which is used where the heads are not prefix free."""
    heads = {g: pair_head(g) for g in groups}
    order = sorted(groups, key=heads.__getitem__)
    if any(heads[b].startswith(heads[a]) for a, b in zip(order, order[1:])):
        return _pair_report_plain(groups)
    h, n, nmiss, missing = hashlib.sha256(), 0, 0, []
    h.update(b'[')
    for g in order:
        rq, ms = groups[g]
        head = heads[g]
        keys = sorted(pair_key(g + k) for k in rq)
        assert all(k.startswith(head) for k in keys), 'pair key head'
        for k in keys:
            h.update((',' if n else '').encode() + json.dumps(k, ensure_ascii=False).encode('utf-8'))
            n += 1
        if ms:
            miss = sorted(pair_key(g + k) for k in ms)
            assert all(k.startswith(head) for k in miss), 'pair key head'
            missing += miss
            nmiss += len(miss)
    h.update(b']')
    return {'required': n, 'reachable': n - nmiss, 'missing': missing, 'required_sha256': h.hexdigest()}


def _conflict(failures, keeps, M, interps, C, exits, entries, tcs, masks, budget):
    """A required (E/K) projected word of one interpretation that another
    interpretation cannot produce from the same start context under the same
    projection: universal S and the obligation cannot both hold for any
    candidate (NI27)."""
    for i, (kind, qid, w) in enumerate(failures):
        if kind not in ('K', 'E'):
            continue
        bit, tc = qid['profile'], tcs[qid['time_class']]
        x = tuple(w['context'])
        pw = [tuple(e) for e in w['projected']]
        for ai, (o, g) in enumerate(interps):
            if ai == qid['assignment']:
                continue
            P = Product(build_side('T', M, o, g, bit, tc, C, exits, entries), masks, qid['goal_rights'], budget)
            if _reach_within(P, P.start_states(x, w['mask']), pw, None, keeps[i], kind == 'K', budget) is None:
                return True
    return False
