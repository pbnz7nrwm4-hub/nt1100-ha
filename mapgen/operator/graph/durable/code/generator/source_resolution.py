"""APEX MAP source resolution engine (SR-01..SR-12, rule version 1).

Only narrows legal transition language or access of the frozen compiler output.
Every resolution is keyed by the exact source identity and context digest and
must carry an SR-12 isolation/reachability proof when it narrows.  Anything not
proven stays a blocker.  No per-ID branch, no geometry/name/angle inference,
no history promotion, no network access.

Semantics of the product automaton mirror CONTRACT.md "Normatywny automat"
(reference/graph2.py Query.mode/step/advance) but are implemented here
independently on the compiler IR.  release/sr_evaluator.py re-derives the
proofs without importing this module.
"""
import bisect, collections, hashlib, heapq, json

RULE_VERSION = 1
RULES = {
    'SR-01': 'redundant members: exact duplicate copies only, never via-way repeats',
    'SR-02': 'exact incidence: shared node IDs only, no connector inference',
    'SR-03': 'NO: union of forbidden patterns over all credible interpretations',
    'SR-04': 'ONLY: per-trigger intersection of prefix languages, OR only for proven alternatives',
    'SR-05': 'history: diagnostics only, never promotes',
    'SR-06': 'inactive constraints: independent proof on resolved edges only',
    'SR-07': 'access hierarchy: most restrictive at equal scope, unknown never grants',
    'SR-08': 'direction/conditions: unknown restricting narrows, alternating needs SR-12',
    'SR-09': 'physical envelope: unknown limit = conservative closure + SR-12',
    'SR-10': 'lanes: exact alignments only; turn-lane exclusivity without edge binding = blocker',
    'SR-11': 'ledger: every original row exactly once plus new-blocker ledger',
    'SR-12': 'isolation/reachability: product automaton proof, no required loss',
}
DEFAULT_LIMITS = {
    'context_hops': 4,            # initial undirected radius around affected edges
    'max_context_edges': 6000,    # joint cluster context
    'max_states': 3_000_000,      # product states expanded per cluster (all runs)
    'max_windows': 64,            # distinct time-window signatures per cluster
    'window_s': 86400,            # maximum query window
    'max_interpretations': 64,    # SR-03/04 enumeration bound
    'context_hops_max': 16,       # MAP-SR-001 expansion ladder (hops doubled on loss)
    'max_window_enum': 200_000,   # MAP-SR-002 strata combinations enumerated per context
    'max_fixpoint_rounds': 64,    # MAP-SR-006 rounds before a release blocker
}
RANK = {0: 0, 2: 1, 1: 2}         # CLOSED < DESTINATION < THROUGH


class Blocked(ValueError):
    """Resolution impossible; carries a precise reason and missing evidence."""
    def __init__(self, rule, reason, missing=None):
        super().__init__(f'{rule}: {reason}')
        self.rule, self.reason, self.missing = rule, reason, missing


# ---------------------------------------------------------------- data model
def canon(x):
    def check(v):
        if isinstance(v, float):
            raise ValueError('float in canonical resolution data')
        if isinstance(v, dict):
            for k, y in v.items():
                if not isinstance(k, str):
                    raise ValueError('non-string key in canonical data')
                check(y)
        elif isinstance(v, (list, tuple)):
            for y in v:
                check(y)
    check(x)
    return json.dumps(x, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def digest(x):
    return hashlib.sha256(canon(x).encode()).hexdigest()


def resolution_key(kind, source_id, source_version, pbf_sha256, context, rule_id,
                   profile, direction, condition_scope):
    if source_version is None:
        raise Blocked('SR-11', 'missing source version', 'OSM element version in pinned extract')
    if context is None:
        raise Blocked('SR-12', 'missing resolution context', 'context edges/groups')
    if not pbf_sha256 or len(pbf_sha256) != 64:
        raise Blocked('SR-11', 'missing PBF identity', 'pinned PBF SHA-256')
    if rule_id not in RULES:
        raise ValueError('unknown rule ' + str(rule_id))
    key = {'kind': kind, 'source_id': int(source_id), 'source_version': int(source_version),
           'pbf_sha256': pbf_sha256, 'context_sha256': digest(context), 'rule_id': rule_id,
           'rule_version': RULE_VERSION, 'profile': profile, 'direction': direction,
           'condition_scope': condition_scope}
    key['key_sha256'] = digest(key)
    return key


# ---------------------------------------------------------------- SR-10 lanes
def lane_alignments(tags, direction):
    """Credible alignments of non-directional :lanes lists on a two-way road.
    Without lanes:forward/backward every split is credible; with them only the
    exact split.  Lists ordered left->right in way direction; backward lanes
    first (OSM :lanes convention for two-way ways).  Never zips unequal arrays."""
    out = []
    for key, value in sorted(tags.items()):
        parts = key.split(':')
        if len(parts) != 2 or parts[1] != 'lanes' or parts[0] not in (
                'access', 'vehicle', 'motor_vehicle', 'motorcar', 'motorcycle'):
            continue
        out.append((parts[0], value.split('|')))
    if not out:
        return None
    n = {len(v) for _, v in out}
    if len(n) != 1:
        return []
    n = n.pop()
    fw, bw = tags.get('lanes:forward'), tags.get('lanes:backward')
    if fw is not None and bw is not None:
        if not (fw.isdigit() and bw.isdigit()) or int(fw) + int(bw) != n:
            return []
        splits = [int(bw)]
    else:
        splits = list(range(1, n))   # each direction needs >=1 lane on a two-way road
    al = []
    for k in splits:
        sel = (lambda v: v[k:]) if direction == 'forward' else (lambda v: v[:k])
        al.append({scope: sel(v) for scope, v in out})
    return al


def lane_resolution(tags, prof, direction, base_mode):
    """Return 'PASS'/'DESTINATION'/'CLOSED' if every credible alignment agrees
    and no lane-exclusive turn binding is needed, else raise Blocked."""
    from access_policy import ALLOW, DENY, DEST
    if any(k.startswith('turn:lanes') for k in tags):
        raise Blocked('SR-10', 'turn-lane exclusivity needs exact turn-to-edge binding',
                      'source binding of turn:lanes arrows to directed edges (angle inference forbidden)')
    order = [prof, 'motor_vehicle', 'vehicle', 'access']
    als = lane_alignments(tags, direction)
    if not als:
        raise Blocked('SR-10', 'no exact lane alignment', 'consistent lane counts and lanes:forward/backward')
    results = set()
    for al in als:
        lanes = len(next(iter(al.values())))
        best = 'CLOSED'
        for i in range(lanes):
            v = None
            for s in order:
                if s in al and al[s][i] != '':
                    v = al[s][i]
                    break
            m = base_mode if v is None else 'PASS' if v in ALLOW else 'DESTINATION' if v in DEST else 'CLOSED' if v in DENY else 'UNKNOWN'
            if m == 'UNKNOWN':
                raise Blocked('SR-10', 'unknown lane value', 'lane access value in MPF-01 vocabulary')
            if {'CLOSED': 0, 'DESTINATION': 1, 'PASS': 2}[m] > {'CLOSED': 0, 'DESTINATION': 1, 'PASS': 2}[best]:
                best = m
        results.add(best)
    if len(results) != 1:
        raise Blocked('SR-10', 'credible lane alignments disagree: ' + ','.join(sorted(results)),
                      'lanes:forward/lanes:backward or directional :lanes keys')
    return results.pop()


# ------------------------------------------------- SR-03/04 interpretations
def only_intersection(langs):
    """Intersect prefix-cylinder languages (lists of tuples); None = unconstrained."""
    cur = None
    for L in langs:
        if L is None:
            continue
        if cur is None:
            cur = set(L)
            continue
        nxt = set()
        for p in cur:
            for q in L:
                if q[:len(p)] == p:
                    nxt.add(q)
                elif p[:len(q)] == q:
                    nxt.add(p)
        cur = nxt
    if cur is None:
        return None
    # canonical: remove strict extensions of an accepted shorter prefix
    keep = sorted(cur, key=lambda s: (len(s), s))
    out = []
    for s in keep:
        if not any(s[:len(p)] == p for p in out):
            out.append(s)
    return sorted(out)


def interpretations(comp, mem, value):
    """Enumerate credible (from, via, to) member sets.  Raises Blocked."""
    roles = collections.Counter(r for _, _, r in mem)
    bad = [m for m in mem if m[2] not in ('from', 'to', 'via', 'location_hint')]
    if bad:
        raise Blocked('SR-01', 'unbound member role ' + repr(sorted({m[2] for m in bad})),
                      'role of every member (malformed roles cannot be ignored)')
    dup = [m for m, c in collections.Counter(map(tuple, mem)).items() if c > 1]
    via = sorted({(t, i) for t, i, r in mem if r == 'via'})
    if dup:
        if any(t == 'way' for t, _ in via):
            raise Blocked('SR-01', 'repeated via-way member order', 'unambiguous via-way chain')
        if len(via) != 1:
            raise Blocked('SR-01', 'duplicate members without single node via', None)
    eff = sorted({tuple(m) for m in mem if m[2] != 'location_hint'})
    via = [(t, i) for t, i, r in eff if r == 'via']
    fr = sorted({i for t, i, r in eff if r == 'from'})
    to = sorted({i for t, i, r in eff if r == 'to'})
    if any(t != 'way' for t, i, r in eff if r in ('from', 'to')):
        raise Blocked('SR-02', 'non-way from/to member', None)
    if not via:
        raise Blocked('SR-03', 'missing via', 'bounded via evidence (not inferred)')
    if len(via) > 1 or via[0][0] != 'node':
        if not fr or not to:
            raise Blocked('SR-03', 'missing role with via-way chain', 'from/to members of via-way chain')
        if len(fr) > 1 and value != 'no_entry' or len(to) > 1 and value != 'no_exit':
            raise Blocked('SR-04' if value.startswith('only_') else 'SR-03', 'multi member via-way chain', None)
        return [{'from': fr, 'via': via, 'to': to}], False
    n = via[0][1]
    if n not in comp.nodes:
        raise Blocked('SR-02', 'via node absent from pinned extract', 'via node')
    incident = sorted(comp.source_incident.get(n, ()))
    for w in fr + to:
        if w not in comp.ways:
            raise Blocked('SR-02', 'member way absent', 'member way')
        if n not in comp.ways[w][0]:
            raise Blocked('SR-02', 'via not incident on source way (no connector inference)',
                          'source correction binding a connector to this relation')
    if value.startswith('no_') and not value.endswith('u_turn') and (not fr or not to) and len(incident) == 2 and \
            all(comp.ways[w][0].count(n) == 1 and n in (comp.ways[w][0][0], comp.ways[w][0][-1]) for w in incident):
        # OF13 (31.12.2026): two pieces of one road meet here, there is no junction and nothing to turn into. Guessing the missing member
        # closed the DK86 (Murckowska) in Katowice: relation 9637955 "Na czas przebudowy", no_left_turn without a from.
        raise Blocked('SR-03', 'incomplete restriction on a plain continuation of a road', 'the missing from/to member')
    cf = fr if fr else incident
    ct = to if to else incident
    if not cf or not ct:
        raise Blocked('SR-03', 'empty incident index at via', 'complete incident index')
    out = []
    multi_native_from = value == 'no_entry' and len(fr) > 1
    multi_native_to = value == 'no_exit' and len(to) > 1
    fs = [cf] if multi_native_from else [[x] for x in cf]
    ts = [ct] if multi_native_to else [[x] for x in ct]
    for f in fs:
        for t in ts:
            # documented OSM role constraint: from==to only for U-turns
            if len(f) == 1 and len(t) == 1 and f == t and not value.endswith('u_turn') and (not fr or not to):
                continue
            out.append({'from': f, 'via': via, 'to': t})
    if not out:
        raise Blocked('SR-03', 'no credible interpretation', None)
    if len(out) > DEFAULT_LIMITS['max_interpretations']:
        raise Blocked('SR-03', 'interpretation limit exhausted', None)
    return out, len(out) > 1


def members_of(interp):
    return ([('way', w, 'from') for w in interp['from']] + [(t, i, 'via') for t, i in interp['via']] +
            [('way', w, 'to') for w in interp['to']])


def resolve_relation(comp, rid, mem, t, rules):
    """rules: list of (bit, prof, value, cid).  Returns list of candidate
    groups and statuses, flag whether SR-12 is needed.  Raises Blocked."""
    groups, statuses, needs = [], [], False
    for bit, prof, value, cid in rules:
        if value not in getattr(comp, 'RESTR', ()) and not value.startswith(('no_', 'only_')):
            raise Blocked('SR-03', 'unsupported restriction ' + value, None)
        interps, multi = interpretations(comp, mem, value)
        results = []
        for it in interps:
            try:
                seq, dead, inactive = comp.paths(members_of(it), value, bit)
            except (ValueError, KeyError) as err:
                raise Blocked('SR-04' if value.startswith('only_') else 'SR-03',
                              f'interpretation {it["from"]}->{it["to"]} not representable: {err}', None)
            results.append((it, seq, dead, inactive))
        if value.startswith('no_'):
            union = sorted({tuple(s) for _, seq, _, _ in results for s in seq})
            if union:
                groups.append({'relation': rid, 'kind': 1, 'condition': cid, 'mask': bit, 'patterns': [list(s) for s in union]})
            statuses.append({'profile': prof, 'value': value, 'condition': cid,
                             'status': 'SR03_NO_UNION' if multi else 'COMPILED' if union else 'INACTIVE_BY_VERIFIED_GRAPH_POLICY',
                             'interpretations': len(interps), 'patterns': [list(s) for s in union]})
            needs |= multi and bool(union)
        else:
            if any(dead for _, _, dead, _ in results):
                if multi:
                    raise Blocked('SR-04', 'ONLY_DEAD under competing interpretations', 'exact obligation and closed mandated exits')
                it, seq, dead, _ = results[0]
                groups.append({'relation': rid, 'kind': 3, 'condition': cid, 'mask': bit, 'patterns': [list(s) for s in dead]})
                statuses.append({'profile': prof, 'value': value, 'condition': cid, 'status': 'COMPILED_ONLY_DEAD', 'patterns': [list(s) for s in dead]})
                continue
            triggers = sorted({s[0] for _, seq, _, _ in results for s in seq})
            final = []
            for x in triggers:
                langs = []
                for _, seq, _, _ in results:
                    mine = [tuple(s) for s in seq if s[0] == x]
                    langs.append(mine if mine else None)     # trigger absent: no constraint
                inter = only_intersection(langs)
                if inter is not None and not inter:
                    raise Blocked('SR-04', f'empty intersection for trigger {x} (not ONLY_DEAD)',
                                  'source evidence selecting one interpretation')
                final += inter or []
            final = sorted(set(final))
            for a in final:
                for b in final:
                    if a != b and b[:len(a)] == a:
                        raise Blocked('SR-04', 'strict prefix inside ONLY group', None)
            if final:
                groups.append({'relation': rid, 'kind': 2, 'condition': cid, 'mask': bit, 'patterns': [list(s) for s in final]})
            statuses.append({'profile': prof, 'value': value, 'condition': cid,
                             'status': 'SR04_ONLY_INTERSECTION' if multi else 'COMPILED' if final else 'INACTIVE_BY_VERIFIED_GRAPH_POLICY',
                             'interpretations': len(interps), 'patterns': [list(s) for s in final]})
            needs |= multi and bool(final)
    return groups, statuses, needs


# ---------------------------------------------------------- SR-12 prover
# MAP-SR-001: the proof compares *continuations*, never bare node/edge
# presence.  Every global route decomposes into maximal segments inside the
# context C.  Because every maneuver pattern touching C lies wholly inside C
# (closure, otherwise "pattern straddles context"), a segment enters C with an
# empty C-automaton state and leaves it only through an outside exit edge,
# whose traversal discharges (NO) or violates (ONLY) every pending obligation.
# A segment is therefore characterised by
#   entry  = boundary node x phase (0 start-destination prefix, 1 through,
#            2 terminal destination) x (start_dest, goal_dest) permissions, or a
#            forced local start edge,
#   goal   = ('x', exit edge, phase after the exit edge)   -- continuation
#            ('e', local edge)                              -- terminal edge
# The candidate covers an original goal when it reaches the same terminal edge,
# or the same exit edge in a phase at least as permissive (0 >= 1 >= 2: phase 0
# may still use destination edges as prefix, phase 2 may only finish).
PHASE_DOM = {0: (0,), 1: (0, 1), 2: (0, 1, 2)}
POLICY_MODULES = ('access_policy.py', 'conditional.py', 'lane_policy.py', 'physical_policy.py')


class MergeNeeded(Exception):
    """An expanded context reaches seeds of other live items: they must be proven jointly."""
    def __init__(self, items):
        super().__init__('merge')
        self.items = items


class Window:
    """Set of elementary time strata (signatures) forming a query window."""
    def __init__(self, sigs, active):
        self.sigs = sigs        # frozenset of frozensets of active known cids
        self.active = active    # union of known cids active somewhere in window


def time_windows(cond_rows, cids, start, end, limits):
    """MAP-SR-002: every feasible query window [a,b), start<=a<b<=end, b-a<=W
    (integer UTC seconds, half open).  Strata are the elementary intervals
    between condition boundaries inside the coverage.  A window touches strata
    i..j (i<j) iff it can start in stratum i and end in stratum j: the shortest
    such window is [ps[i+1]-1, ps[j]+1) of length ps[j]-ps[i+1]+2, so the
    combination is feasible iff that length <= W.  Windows that start or end
    inside an interval, cross a boundary by one second, or touch the coverage
    bounds are all represented.  UNKNOWN conditions (kind 2) are always active
    and handled in Variant.mode; they do not create strata.  Exhausting the
    enumeration budget is a RELEASE_BLOCKER, never a truncation."""
    cids = sorted({c for c in cids if c and cond_rows[c - 1]['kind'] == 1})
    if not cids:
        return [Window(frozenset([frozenset()]), frozenset())], {'strata': 1, 'windows': 1, 'enumerated': 1}
    pts = {start, end}
    iv = {}
    for c in cids:
        ivs = [tuple(x) for x in cond_rows[c - 1]['intervals']]
        iv[c] = ivs
        for a, b in ivs:
            if start < a < end: pts.add(a)
            if start < b < end: pts.add(b)
    ps = sorted(pts)
    starts = {c: [a for a, b in iv[c]] for c in cids}
    def act(c, x):
        i = bisect.bisect_right(starts[c], x) - 1
        return i >= 0 and iv[c][i][0] <= x < iv[c][i][1]
    sig = [frozenset(c for c in cids if act(c, x)) for x in ps[:-1]]
    seen = {}
    W = limits['window_s']
    n = len(ps) - 1
    enumerated = 0
    for i in range(n):
        acc = set()
        for j in range(i, n):
            if j > i and ps[j] - ps[i + 1] + 2 > W:
                break
            enumerated += 1
            if enumerated > limits['max_window_enum']:
                raise Blocked('SR-12', 'time window enumeration limit exhausted', 'smaller context or coverage')
            acc.add(sig[j])
            key = frozenset(acc)
            if key not in seen:
                seen[key] = Window(key, frozenset().union(*acc))
                if len(seen) > limits['max_windows']:
                    raise Blocked('SR-12', 'time window budget exceeded', None)
    order = sorted(seen, key=lambda s: sorted(sorted(x) for x in s))
    return [seen[k] for k in order], {'strata': n, 'windows': len(seen), 'enumerated': enumerated}


class Variant:
    """One side of the comparison: edge modes + groups restricted to context.
    Outside edges adjacent to the boundary are present (identical on both
    sides) so that exit/entry transitions are evaluated with real modes."""
    def __init__(self, edges, masks, rules, groups, cond_rows):
        self.edges = edges          # label -> edge dict (topology only)
        self.masks = masks          # label -> (access_mask, destination_mask)
        self.rules = rules          # label -> [(mask, cid, effect)]
        self.groups = groups        # list of (cid, mask, kind, [tuple patterns])
        self.cond = cond_rows
        self.start_index = collections.defaultdict(list)
        self._mode = {}
        for gid, (_, _, _, pats) in enumerate(groups):
            for f in sorted({p[0] for p in pats}):
                self.start_index[f].append(gid)

    def mode(self, label, bit, window):
        k = (label, bit, id(window))
        if k in self._mode:
            return self._mode[k]
        am, dm = self.masks[label]
        base = 0 if not am & bit else 2 if dm & bit else 1
        rs = [r for r in self.rules.get(label, ()) if r[0] & bit]
        result = 1
        for s in window.sigs:
            known, unknown = [], []
            for _, cid, eff in rs:
                kind = self.cond[cid - 1]['kind']
                if kind == 2:
                    if eff != 1:
                        unknown.append(eff)
                elif cid in s:
                    known.append(eff)
            effective = min(known, key=RANK.get) if known else base
            result = min([result, effective, *unknown], key=RANK.get)
        self._mode[k] = result
        return result

    def active(self, cid, window):
        return cid == 0 or self.cond[cid - 1]['kind'] == 2 or cid in window.active

    def step(self, state, eid, bit, window):
        out = set()
        for gid, act in state:
            _, _, kind, seqs = self.groups[gid]
            if kind == 3 and not act:
                return None
            adv, complete = [], False
            for i, n in act:
                s = seqs[i]
                if s[n] == eid:
                    if n + 1 == len(s): complete = True
                    else: adv.append((i, n + 1))
            if kind == 1 and complete: return None
            if kind in (2, 3) and not complete and not adv: return None
            if kind == 2 and complete: continue
            if kind == 3 and complete: out.add((gid, ()))
            elif adv: out.add((gid, tuple(adv)))
        for gid in self.start_index.get(eid, ()):
            cid, m, kind, seqs = self.groups[gid]
            if not m & bit or not self.active(cid, window): continue
            hits = tuple((i, 1) for i, s in enumerate(seqs) if s[0] == eid and len(s) > 1)
            if kind == 3 and any(s == (eid,) for s in seqs): out.add((gid, ()))
            if hits: out.add((gid, hits))
        return tuple(sorted(out))

    def transition(self, lab, bit, window, st, ph, start_dest, goal_dest):
        """Normative automaton step (CONTRACT Query.advance): mode, phase, groups."""
        m = self.mode(lab, bit, window)
        if m == 0:
            return None
        if m == 2:
            if ph == 0 and start_dest: nph = 0
            elif goal_dest: nph = 2
            else: return None
        else:
            if ph == 2: return None
            nph = 1
        ns = self.step(st, lab, bit, window)
        if ns is None:
            return None
        return ns, nph


def explore(var, out_adj, exits, bit, window, start_node, start_phase, start_dest, goal_dest, forced, budget):
    """Dijkstra on the product (node, automaton state, phase).
    Returns {goal: cost}; goals ('e', label) = terminal edge traversal,
    ('x', exit_label, phase) = legal continuation leaving the context."""
    best = {}
    reach = {}
    tie = 0
    heap = [(0, tie, start_node, (), start_phase, forced)]
    while heap:
        cost, _, node, st, ph, first = heapq.heappop(heap)
        if first is None:
            k = (node, st, ph)
            if k in best and best[k] <= cost:
                continue
            best[k] = cost
            budget[0] += 1
            if budget[0] > budget[1]:
                raise Blocked('SR-12', 'product-state budget exhausted', None)
            for x in exits.get(node, ()):
                r = var.transition(x, bit, window, st, ph, start_dest, goal_dest)
                if r is None:
                    continue
                g = ('x', x, r[1])
                if g not in reach or reach[g] > cost:
                    reach[g] = cost
            cands = out_adj.get(node, ())
        else:
            cands = (first,)
        for lab in cands:
            r = var.transition(lab, bit, window, st, ph, start_dest, goal_dest)
            if r is None:
                continue
            ns, nph = r
            nc = cost + var.edges[lab]['length_m']
            if ('e', lab) not in reach or reach[('e', lab)] > nc:
                reach[('e', lab)] = nc
            tie += 1
            heapq.heappush(heap, (nc, tie, var.edges[lab]['to'], ns, nph, None))
    return reach


def covered(goal, reach):
    """Cost at which `reach` covers `goal` (phase dominance for exits), else None."""
    if goal[0] == 'e':
        return reach.get(goal)
    best = None
    for q in PHASE_DOM[goal[2]]:
        c = reach.get(('x', goal[1], q))
        if c is not None and (best is None or c < best):
            best = c
    return best


def context_edges(comp, seeds, groups, hops):
    """Undirected hop expansion, then closure under group patterns so that no
    pattern straddles the context boundary."""
    by_label = comp._sr_by_label
    nodes = set()
    for lab in seeds:
        e = by_label[lab]; nodes |= {e['from'], e['to']}
    frontier = set(nodes)
    for _ in range(hops):
        nxt = set()
        for n in frontier:
            for e in comp.byout.get(n, ()) + comp.byin.get(n, ()):
                for x in (e['from'], e['to']):
                    if x not in nodes: nxt.add(x)
        nodes |= nxt; frontier = nxt
    C = {e['label'] for n in nodes for e in comp.byout.get(n, ())} | {e['label'] for n in nodes for e in comp.byin.get(n, ())}
    C = {l for l in C if by_label[l]['from'] in nodes and by_label[l]['to'] in nodes} | set(seeds)
    pat_by_edge = comp._sr_pattern_index(groups)
    changed = True
    while changed:
        changed = False
        for lab in sorted(C):
            for p in pat_by_edge.get(lab, ()):
                for x in p:
                    if x not in C:
                        C.add(x); changed = True
    return C


# --------------------------------------------- MAP-SR-007/008 context identity
def _file_sha(path):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def policy_sha256(directory=None):
    import os
    d = directory or os.path.dirname(os.path.abspath(__file__))
    h = hashlib.sha256()
    for name in POLICY_MODULES:
        with open(os.path.join(d, name), 'rb') as f:
            h.update(name.encode() + b'\0' + f.read() + b'\0')
    return h.hexdigest()


def tzif_sha256_for(tz):
    import os, zoneinfo
    key = getattr(tz, 'key', None)
    if not key:
        return None
    for root in zoneinfo.TZPATH:
        p = os.path.join(root, key)
        if os.path.isfile(p):
            return _file_sha(p)
    return None


def envelope_doc():
    from physical_policy import PROFILE_ENVELOPES
    return {p: {k: str(v) for k, v in sorted(lim.items())} for p, lim in sorted(PROFILE_ENVELOPES.items())}


def context_identity(comp, given=None):
    """Identity of everything outside the OSM elements that the proof depends on."""
    g = dict(given or {})
    tz = comp.c.tz
    g.setdefault('tz', getattr(tz, 'key', None))
    if not g.get('tzif_sha256'):
        g['tzif_sha256'] = tzif_sha256_for(tz)
    g.setdefault('policy_sha256', policy_sha256())
    g.setdefault('envelope', envelope_doc())
    g['coverage'] = [comp.c.start, comp.c.end]
    return g


def cond_content(rows, cid):
    if cid == 0:
        return [0, []]
    r = rows[cid - 1]
    return [r['kind'], [list(x) for x in r['intervals']]]


def rules_doc(rows, rules):
    return sorted([m, f, cond_content(rows, c)] for m, c, f in rules)


def tag_doc(t):
    return sorted([k, v] for k, v in t.items())


def context_document(comp, C, exits_all, masks_o, rules_o, masks_c, rules_c, go, gc, hops):
    """Canonical SR-12 context (MAP-SR-007/008).  release/sr_evaluator.py
    rebuilds the same document from the pinned XML + emitted graph without
    this module; the digests must match exactly."""
    rows = comp.c.rows
    by = comp._sr_by_label
    ident = comp._sr_ident
    edges = []
    for l in sorted(C):
        e = by[l]
        edges.append([l, e['from'], e['to'], e['length_m'], list(masks_o[l]), rules_doc(rows, rules_o[l]),
                      list(masks_c[l]), rules_doc(rows, rules_c[l])])
    ext = []
    for l in sorted(exits_all):
        e = by[l]
        ext.append([l, e['from'], e['to'], [e['access_mask'], e['destination_mask']], rules_doc(rows, comp._sr_rules.get(l, []))])
    def gdoc(gs):
        return sorted([k, m, cond_content(rows, c), sorted(list(p) for p in pats)] for c, m, k, pats in gs)
    nodes = {by[l]['from'] for l in C} | {by[l]['to'] for l in C}
    way_ids = sorted({by[l]['way'] for l in C} | {by[l]['way'] for l in exits_all})
    ways = []
    for w in way_ids:
        v = comp._sr_versions.get(('way', w))
        if v is None:
            raise Blocked('SR-11', f'missing version of context way {w}', 'OSM way version')
        refs, t = comp.ways[w]
        ways.append([w, v, list(refs), tag_doc(t)])
    rel_ids = set()
    for w in way_ids:
        rel_ids |= comp._sr_rel_by_way.get(w, set())
    for n in nodes:
        rel_ids |= comp._sr_rel_by_node.get(n, set())
    rels = []
    for r in sorted(rel_ids):
        v = comp._sr_versions.get(('relation', r))
        if v is None:
            raise Blocked('SR-11', f'missing version of context relation {r}', 'OSM relation version')
        mem, t = comp.rels[r]
        rels.append([r, v, [list(m) for m in mem], tag_doc(t)])
    barriers = [[n, tag_doc(comp.barriers[n])] for n in sorted(nodes) if n in comp.barriers]
    if not ident.get('tzif_sha256'):
        raise Blocked('SR-12', 'missing TZDB identity', 'pinned TZif SHA-256')
    return {'schema': 'apex-sr-context/2', 'rule_version': RULE_VERSION, 'hops': hops,
            'edges': edges, 'exits': ext, 'groups_original': gdoc(go), 'groups_candidate': gdoc(gc),
            'ways': ways, 'relations': rels, 'barriers': barriers,
            'policy_sha256': ident['policy_sha256'], 'envelope': ident['envelope'],
            'tz': ident['tz'], 'tzif_sha256': ident['tzif_sha256'], 'coverage': ident['coverage']}


def time_scope(comp, cids):
    rows = comp.c.rows
    return sorted(cond_content(rows, c) for c in cids if c)


# ------------------------------------------------------- context admission
def check_context(comp, C, cluster, S):
    """Unresolved neighbours and source completeness inside a context."""
    by = comp._sr_by_label
    for lab in sorted(C):
        w = by[lab]['way']
        if w in S['blocked_ways'] and w not in cluster['ways']:
            raise Blocked('SR-12', f'unresolved edge {lab} in context', 'resolution of neighbouring blocker')
    nodes = {by[l]['from'] for l in C} | {by[l]['to'] for l in C}
    for n in sorted(nodes):
        if n in comp.blocked_nodes:
            raise Blocked('SR-12', f'unresolved barrier node {n} in context', 'barrier resolution')
    unresolved_rel = S['touching'](C) - set(cluster['relations'])
    if unresolved_rel:
        raise Blocked('SR-12', 'unresolved relation in context: ' + ','.join(map(str, sorted(unresolved_rel)[:5])),
                      'resolution of neighbouring relation')
    for r in sorted(cluster['relations']):
        source_complete(comp, r)
    return nodes


def source_complete(comp, rid):
    mem, _ = comp.rels[rid]
    for typ, i, role in mem:
        if typ == 'way':
            if i not in comp.ways or any(n not in comp.nodes for n in comp.ways[i][0]):
                raise Blocked('SR-11', f'incomplete source way {i} of relation {rid}', 'complete pinned member way')
        elif typ == 'node':
            if i not in comp.nodes:
                raise Blocked('SR-11', f'missing source node {i} of relation {rid}', 'pinned member node')
        else:
            raise Blocked('SR-11', f'unsupported member type {typ} of relation {rid}', None)


def _sides(comp, C, cluster, groups_final):
    by = comp._sr_by_label
    masks_o, masks_c, rules_o, rules_c = {}, {}, {}, {}
    for l in C:
        e = by[l]
        if l in cluster['edge_changes']:
            om, orr, cm, crr = cluster['edge_changes'][l]
            masks_o[l], rules_o[l], masks_c[l], rules_c[l] = tuple(om), list(orr), tuple(cm), list(crr)
        else:
            masks_o[l] = masks_c[l] = (e['access_mask'], e['destination_mask'])
            rules_o[l] = rules_c[l] = list(comp._sr_rules.get(l, []))
    narrowing = {id(g) for g in cluster['groups_narrowing']}
    def local_groups(gs):
        out = []
        for g in gs:
            if any(x in C for p in g['patterns'] for x in p):
                if any(x not in C for p in g['patterns'] for x in p):
                    raise Blocked('SR-12', 'pattern straddles context', None)
                out.append((g['condition'], g['mask'], g['kind'], tuple(tuple(p) for p in g['patterns'])))
        return sorted(out, key=lambda g: (g[0], g[1], g[2], g[3]))
    go = local_groups([g for g in groups_final if id(g) not in narrowing])
    gc = local_groups(groups_final)
    return masks_o, rules_o, masks_c, rules_c, go, gc


def reachability(comp, C, cluster, groups_final, limits, hops):
    by = comp._sr_by_label
    nodes = {by[l]['from'] for l in C} | {by[l]['to'] for l in C}
    boundary = sorted(n for n in nodes if any(e['label'] not in C for e in comp.byout.get(n, ()) + comp.byin.get(n, ())))
    exits = {n: sorted(e['label'] for e in comp.byout.get(n, ()) if e['label'] not in C) for n in boundary}
    exits = {n: x for n, x in exits.items() if x}
    entries = sorted(e['label'] for n in boundary for e in comp.byin.get(n, ()) if e['label'] not in C)
    exits_all = sorted({l for x in exits.values() for l in x} | set(entries))
    masks_o, rules_o, masks_c, rules_c, go, gc = _sides(comp, C, cluster, groups_final)
    edges = {l: by[l] for l in list(C) + exits_all}
    for l in exits_all:
        masks_o[l] = masks_c[l] = (by[l]['access_mask'], by[l]['destination_mask'])
        rules_o[l] = rules_c[l] = list(comp._sr_rules.get(l, []))
    doc = context_document(comp, C, exits_all, masks_o, rules_o, masks_c, rules_c, go, gc, hops)
    ctx_sha = digest(doc)
    VO = Variant(edges, masks_o, rules_o, go, comp.c.rows)
    VC = Variant(edges, masks_c, rules_c, gc, comp.c.rows)
    cids = {r[1] for l in edges for r in rules_o[l] + rules_c[l]} | {g[0] for g in go + gc}
    windows, tstats = time_windows(comp.c.rows, cids, comp.c.start, comp.c.end, limits)
    scope = time_scope(comp, cids)
    out_adj = collections.defaultdict(list)
    for l in sorted(C):
        out_adj[by[l]['from']].append(l)
    # structural narrowing proof: per edge and window, candidate mode <= original
    for l in sorted(C):
        for bit in (1, 2):
            for w in windows:
                if RANK[VC.mode(l, bit, w)] > RANK[VO.mode(l, bit, w)]:
                    raise Blocked('SR-12', f'candidate opens {l}', None)
    if not set(go) <= set(gc):
        raise Blocked('SR-12', 'candidate removes an original maneuver group', None)
    uncertain = cluster['uncertain']   # {(label, bit)} whose own legality is unproven
    budget = [0, limits['max_states']]
    lost, gained, detours, pairs = [], [], [], 0
    combos = ((0, True, False), (0, True, True), (1, False, False), (1, False, True), (2, False, True))
    for bit in (1, 2):
        local_edges = sorted(l for l in C if (l, bit) not in uncertain)
        for wi, w in enumerate(windows):
            sources = [(('n', b), b, None) for b in boundary]
            sources += [(('e', l), by[l]['from'], l) for l in local_edges if VO.mode(l, bit, w)]
            for skey, node, forced in sources:
                for ph, sd, gd in combos:
                    if forced is not None and ph == 2:
                        continue          # a route never starts in the terminal phase
                    ro = explore(VO, out_adj, exits, bit, w, node, ph, sd, gd, forced, budget)
                    rc = explore(VC, out_adj, exits, bit, w, node, ph, sd, gd, forced, budget)
                    for g in sorted(rc, key=str):
                        if covered(g, ro) is None:
                            gained.append([bit, wi, list(skey), ph, sd, gd, list(g)])
                    for g, co in sorted(ro.items(), key=lambda kv: str(kv[0])):
                        if g[0] == 'e' and (g[1], bit) in uncertain:
                            continue
                        pairs += 1
                        cc = covered(g, rc)
                        if cc is None:
                            lost.append({'profile_bit': bit, 'window': wi, 'source': list(skey), 'start_phase': ph,
                                         'start_dest': sd, 'goal_dest': gd, 'goal': list(g)})
                        elif cc > co:
                            detours.append(cc - co)
    proof = {
        'model': 'continuation/2', 'hops': hops, 'context_edges': len(C), 'boundary_nodes': len(boundary),
        'exit_edges': sum(len(x) for x in exits.values()), 'entry_edges': len(entries), 'windows': tstats,
        'pairs_checked': pairs, 'product_states': budget[0], 'lost_pairs': len(lost),
        'lost_examples': lost[:20], 'gained_examples': gained[:5],
        'detours': {'count': len(detours), 'max_m': max(detours) if detours else 0, 'sum_m': sum(detours)},
        'affected_edges': sorted(cluster['edge_changes']),
        'uncertain_edges_excluded_as_endpoints': sorted([l, b] for l, b in uncertain),
        'context_sha256': ctx_sha, 'time_scope_sha256': digest(scope),
    }
    return proof, lost, gained


def prove_cluster(comp, cluster, S, limits):
    """MAP-SR-001: prove no required continuation is lost; on loss expand the
    context (hops x2 while within budget) before declaring a blocker."""
    hops = limits['context_hops']
    groups_final = S['groups_final']
    last = None
    seen_C = set()
    while True:
        C = context_edges(comp, cluster['seeds'], groups_final, hops)
        seen_C |= C
        if len(C) > limits['max_context_edges']:
            if last is None:
                raise Blocked('SR-12', f'context budget exceeded ({len(C)} edges)', None)
            err = Blocked('SR-12', f'required reachability lost ({last["lost_pairs"]} pairs); context expansion '
                                   f'beyond {len(C)} edges exceeds budget', 'legal evidence for isolation')
            err.proof = last; err.seen = seen_C
            raise err
        others = set()
        for l in C:
            others |= S['seed_owner'].get(l, set())
        others -= set(cluster['members'])
        if others:
            raise MergeNeeded(sorted(others))
        try:
            check_context(comp, C, cluster, S)
            proof, lost, gained = reachability(comp, C, cluster, groups_final, limits, hops)
        except Blocked as b:
            b.seen = seen_C
            if last is not None:
                b.reason = b.reason + f' (context expanded to {hops} hops after loss)'
                b.proof = last
            raise
        if gained:
            err = Blocked('SR-12', 'candidate reaches a continuation not reachable originally (not a narrowing)', None)
            err.proof = proof; err.seen = seen_C
            raise err
        if not lost:
            proof['expansions'] = [h for h in _hop_ladder(limits) if h < hops]
            return proof, seen_C
        last = proof
        nxt = hops * 2
        if nxt > limits['context_hops_max']:
            err = Blocked('SR-12', f'required reachability lost ({len(lost)} pairs)', 'legal evidence for isolation')
            err.proof = proof; err.seen = seen_C
            raise err
        hops = nxt


def _hop_ladder(limits):
    h, out = limits['context_hops'], []
    while h <= limits['context_hops_max']:
        out.append(h); h *= 2
    return out


def exact_context(comp, cluster, S, limits):
    """MAP-SR-006: EXACT_SINGLE_INTERPRETATION still passes source completeness
    and unresolved-neighbour checks on its own context."""
    hops = limits['context_hops']
    C = context_edges(comp, cluster['seeds'], S['groups_final'], hops) if cluster['seeds'] else set()
    if len(C) > limits['max_context_edges']:
        raise Blocked('SR-12', f'context budget exceeded ({len(C)} edges)', None)
    others = set()
    for l in C:
        others |= S['seed_owner'].get(l, set())
    others -= set(cluster['members'])
    if others:
        raise MergeNeeded(sorted(others))
    check_context(comp, C, cluster, S)
    return {'kind': 'EXACT_SINGLE_INTERPRETATION', 'sr12_required': False, 'context_checked': True,
            'hops': hops, 'context_edges': len(C)}, C


# ------------------------------------------------------------ orchestration
PROFILE_BITS = ((1, 'motorcar'), (2, 'motorcycle'))
WAY_RULE = {'UNKNOWN_BASE_ACCESS_OR_DIRECTION': 'SR-08', 'UNMODELED_PHYSICAL_LIMIT': 'SR-09',
            'UNMODELED_LANE_ACCESS': 'SR-10', 'CONDITIONAL_CONFLICT': 'SR-08',
            'UNMODELED_ACCESS_TAGS': 'SR-08'}
NOT_RESOLVABLE = {'UNMODELED_PHYSICAL_OR_CLASS': ('SR-07', 'unknown class never grants', 'class mapping evidence')}


def _prep(comp):
    comp._sr_by_label = comp.edges.labels if hasattr(comp.edges,'labels') else {e['label']: e for e in comp.edges}
    rules = collections.defaultdict(list)
    for r in comp.access:
        rules[r['edge']].append((r['mask'], r['condition'], r['effect']))
    comp._sr_rules = rules
    comp._sr_dirty = set()


def _flush(comp):
    """Rebuild comp.access once for all edges changed since the last flush (O(rules))."""
    dirty = comp._sr_dirty
    if not dirty:
        return
    comp.access[:] = [r for r in comp.access if r['edge'] not in dirty] + [
        {'edge': l, 'condition': c, 'mask': m, 'effect': f} for l in sorted(dirty) for m, c, f in comp._sr_rules[l]]
    comp._sr_dirty = set()


def _set_edge(comp, label, masks, rules):
    e = comp._sr_by_label[label]
    e['access_mask'], e['destination_mask'] = masks
    if hasattr(comp.edges,'update_edge'): comp.edges.update_edge(e)
    comp._sr_dirty.add(label)
    comp._sr_rules[label] = sorted(rules)
    pot = masks[0]
    for m, c, f in rules:
        if f in (1, 2):
            pot |= m
    comp.potential[label] = pot
    comp.opening_grants = {g for g in comp.opening_grants if g[0] != label} | {
        (label, m) for m, c, f in rules if f in (1, 2)}


def way_candidate(comp, wid, row):
    """SR-07..10: candidate narrowing for a BLOCK_ACCESS_POLICY way.
    Returns edge_changes {label: (orig, orig_rules, cand, cand_rules)} and uncertain {(label,bit)}."""
    reasons = row.get('reasons', [])
    for r in reasons:
        head = r.split(':')[0]
        if head in NOT_RESOLVABLE:
            raise Blocked(*NOT_RESOLVABLE[head])
        if head not in WAY_RULE:
            raise Blocked('SR-07', 'unrecognized way reason ' + head, None)
    refs, t = comp.ways[wid]
    modes = comp.sr_modes[wid]
    changes, uncertain, rules_used = {}, set(), set()
    for e in comp.byway.get(wid, ()):
        lab = e['label']
        d = 'forward' if e['i1'] > e['i0'] else 'backward'
        om = [e['access_mask'], e['destination_mask']]
        orr = list(comp._sr_rules.get(lab, []))
        cm, crr = list(om), list(orr)
        touched = False
        for bit, prof in PROFILE_BITS:
            rs = [x for x in modes[d][4] if x.endswith(':' + prof) or x.startswith('UNMODELED_ACCESS_TAGS')]
            if not rs:
                continue
            touched = True
            uncertain.add((lab, bit))
            bstate = comp.sr_barrier.get(lab, {}).get(bit, 'PASS')
            cap = 1 if bstate == 'PASS' else 2 if bstate == 'DESTINATION' else 0
            # original = most permissive credible: THROUGH (capped only by proven barrier)
            om[0] = om[0] | bit if cap else om[0] & ~bit
            om[1] = om[1] | bit if cap == 2 else om[1] & ~bit
            orr = [x for x in orr if not x[0] & bit]
            heads = {x.split(':')[0] for x in rs}
            cand_mode, cand_rules = 0, []
            if heads == {'UNMODELED_LANE_ACCESS'}:
                rules_used.add('SR-10')
                lane = lane_resolution(t, prof, d, 'PASS')
                if lane != 'CLOSED':
                    t2 = {k: v for k, v in t.items() if not (len(k.split(':')) >= 2 and k.split(':')[1] == 'lanes' and k.split(':')[0] in ('access', 'vehicle', 'motor_vehicle', 'motorcar', 'motorcycle'))}
                    am2, dm2, rr2, _, why2 = comp.way_access(wid, t2, d)
                    if any(x.endswith(':' + prof) for x in why2):
                        raise Blocked('SR-10', 'way-level access uncertain after lane projection', None)
                    m2 = 0 if not am2 & bit else 2 if dm2 & bit else 1
                    cand_mode = min(m2, 2 if lane == 'DESTINATION' else 1, key=RANK.get) if m2 else 0
                    cand_rules = [(b, c, (2 if lane == 'DESTINATION' and f == 1 else f)) for b, c, f in rr2 if b == bit]
            else:
                rules_used |= {WAY_RULE[h] for h in heads}
            cand_mode = min(cand_mode, cap, key=RANK.get)
            if cap == 2:
                cand_rules = [(b, c, 2 if f == 1 else f) for b, c, f in cand_rules]
            elif cap == 0:
                cand_rules = []
            cm[0] = cm[0] | bit if cand_mode else cm[0] & ~bit
            cm[1] = cm[1] | bit if cand_mode == 2 else cm[1] & ~bit
            crr = [x for x in crr if not x[0] & bit] + cand_rules
        if touched:
            changes[lab] = (tuple(om), sorted(orr), tuple(cm), sorted(crr))
    if not changes:
        raise Blocked('SR-07', 'no directed edge to resolve', None)
    return changes, uncertain, sorted(rules_used)


def _relation_dep(comp, rid, mem, groups, way_items):
    """Way items whose tentative state the relation candidate relied on:
    member ways, ways incident to via nodes (interpretation enumeration) and
    ways of every pattern edge."""
    ws = {w for typ, w, r in mem if typ == 'way'}
    for typ, n, r in mem:
        if typ == 'node' and r == 'via':
            ws |= set(comp.source_incident.get(n, ()))
    for g in groups:
        for p in g['patterns']:
            for l in p:
                ws.add(comp._sr_by_label[l]['way'])
    return {w for w in ws if w in way_items}


def resolve(comp, versions, pbf_sha256, limits=None, log=None, context_ids=None):
    """Run SR-01..SR-12 on a compiler that has executed build_edges and
    build_relations.  MAP-SR-006: clusters are proven to a deterministic
    greatest fixpoint: each round proves every live cluster against the same
    state; all rejections of a round are applied together (reverting edges,
    marking items unresolved, cascading to dependent relations) and the next
    round re-verifies everything.  The result does not depend on processing
    order.  Mutates comp only for clusters accepted in the final round."""
    L = dict(DEFAULT_LIMITS, **(limits or {}))
    _prep(comp)
    comp._sr_versions = versions or {}
    comp._sr_ident = context_identity(comp, context_ids)
    comp._sr_rel_by_way = collections.defaultdict(set)
    comp._sr_rel_by_node = collections.defaultdict(set)
    for rid, (mem, _) in comp.rels.items():
        for typ, i, r in mem:
            (comp._sr_rel_by_way if typ == 'way' else comp._sr_rel_by_node)[i].add(rid)
    report = {'rule_version': RULE_VERSION, 'limits': L, 'ways': {}, 'relations': {}, 'clusters': [],
              'context_identity': {**{k: comp._sr_ident[k] for k in ('tz', 'tzif_sha256', 'policy_sha256', 'coverage')},
                                   'envelope_sha256': digest(comp._sr_ident['envelope'])}}
    def vers(kind, i):
        return versions.get((kind, i)) if versions is not None else None
    # 1. way candidates (tentatively applied)
    way_items = {}
    for row in list(comp.blockers):
        if row['kind'] != 'way' or row['status'] != 'BLOCK_ACCESS_POLICY':
            continue
        wid = row['id']
        try:
            if vers('way', wid) is None:
                raise Blocked('SR-11', 'missing source version', 'OSM way version')
            ch, unc, used = way_candidate(comp, wid, row)
            way_items[wid] = {'changes': ch, 'uncertain': unc, 'rules': used, 'row': row}
        except Blocked as b:
            report['ways'][wid] = {'status': 'BLOCKED', 'rule': b.rule, 'reason': b.reason, 'missing_evidence': b.missing,
                                   'class': blocker_class(b)}
    saved = {}
    for wid, it in sorted(way_items.items()):
        for lab, (om, orr, cm, crr) in sorted(it['changes'].items()):
            e = comp._sr_by_label[lab]
            saved[lab] = ((e['access_mask'], e['destination_mask']), list(comp._sr_rules.get(lab, [])), comp.potential[lab])
            _set_edge(comp, lab, cm, crr)
        comp.blocked_ways.discard(wid)
    _flush(comp)
    # RCC-01: relation candidates may read a tentative SR-07..10 bit only as ACCESS (dependency recorded and
    # proven by SR-12); a tentative closure of an uncertain bit is never a proof of inactivity.
    comp.sr_candidate_bits = {x for it in way_items.values() for x in it['uncertain']}
    # 2. relation candidates on the tentative graph
    rel_items = {}
    for row in list(comp.blockers):
        if row['kind'] != 'relation' or row['status'] != 'BLOCK_SOURCE_RELATION':
            continue
        rid = row['id']
        mem, t = comp.rels[rid]
        try:
            if vers('relation', rid) is None:
                raise Blocked('SR-11', 'missing source version', 'OSM relation version')
            source_complete(comp, rid)
            rules = []
            for bit, prof in PROFILE_BITS:
                for value, cid in comp.relation_profile(t, prof):
                    rules.append((bit, prof, value, cid))
            groups, statuses, needs = resolve_relation(comp, rid, mem, t, rules)
            dep = _relation_dep(comp, rid, mem, groups, way_items)
            rel_items[rid] = {'groups': groups, 'statuses': statuses, 'needs': needs, 'dep': dep, 'row': row}
        except Blocked as b:
            report['relations'][rid] = {'status': 'BLOCKED', 'rule': b.rule, 'reason': b.reason, 'missing_evidence': b.missing,
                                        'class': blocker_class(b)}
        except (ValueError, KeyError) as err:
            report['relations'][rid] = {'status': 'BLOCKED', 'rule': 'SR-03', 'reason': str(err), 'missing_evidence': None,
                                        'class': blocker_class(Blocked('SR-03', str(err)))}
    comp.sr_candidate_bits = set()
    base_groups = list(comp.groups)
    blocked_ways0 = set(comp.blocked_ways)          # without live way items
    blocked_rel0 = {r['id'] for r in comp.blockers if r['kind'] == 'relation'} - set(rel_items)

    def seeds_of(k):
        kind, i = k
        if kind == 'way':
            return sorted(way_items[i]['changes'])
        s = sorted({x for g in rel_items[i]['groups'] for p in g['patterns'] for x in p})
        return s or sorted(e['label'] for typ, w, r in comp.rels[i][0] if typ == 'way' for e in comp.byway.get(w, ()))

    items = [('way', w) for w in sorted(way_items)] + [('relation', r) for r in sorted(rel_items)]
    alive = set(items)
    unions = []
    cache = {}
    rejected_log = []
    rounds = 0
    while True:
        rounds += 1
        if rounds > L['max_fixpoint_rounds']:
            for k in sorted(alive):
                rejected_log.append({'members': [list(k)], 'status': 'REJECTED', 'rule': 'SR-12', 'round': rounds,
                                     'reason': 'fixpoint round limit exhausted', 'class': 'IMPLEMENTATION_DEFECT_OR_LIMIT'})
            alive = set()
        # --- state for this round
        for k in items:
            if k[0] == 'way':
                for lab, (om, orr, cm, crr) in way_items[k[1]]['changes'].items():
                    if k in alive: _set_edge(comp, lab, cm, crr)
                    else:
                        m, r, p = saved[lab]; _set_edge(comp, lab, m, r); comp.potential[lab] = p
        _flush(comp)
        alive_ways = {i for kind, i in alive if kind == 'way'}
        alive_rels = {i for kind, i in alive if kind == 'relation'}
        comp.blocked_ways = blocked_ways0 | (set(way_items) - alive_ways)
        unresolved_rel = blocked_rel0 | (set(rel_items) - alive_rels)
        rel_touch = collections.defaultdict(set)
        rel_nodes = collections.defaultdict(set)
        for rid in unresolved_rel:
            for typ, i, r in comp.rels[rid][0]:
                if typ == 'way':
                    for e in comp.byway.get(i, ()):
                        rel_touch[e['label']].add(rid)
                elif typ == 'node':
                    rel_nodes[i].add(rid)
        def touching(C, rel_touch=rel_touch, rel_nodes=rel_nodes):
            out = set()
            for l in C:
                out |= rel_touch.get(l, set())
                e = comp._sr_by_label[l]
                out |= rel_nodes.get(e['from'], set()) | rel_nodes.get(e['to'], set())
            return out
        groups_final = base_groups + [g for r in sorted(alive_rels) for g in rel_items[r]['groups']]
        pidx = collections.defaultdict(list)
        for g in groups_final:
            for p in g['patterns']:
                for x in p:
                    pidx[x].append(p)
        comp._sr_pattern_index = lambda gs, pidx=pidx: pidx
        seed_owner = collections.defaultdict(set)
        for k in sorted(alive):
            for l in seeds_of(k):
                seed_owner[l].add(k)
        S = {'blocked_ways': comp.blocked_ways, 'touching': touching, 'groups_final': groups_final,
             'seed_owner': seed_owner}
        # --- clusters: interaction union-find + persisted merges from expansions
        parent = {k: k for k in alive}
        def find(k):
            while parent[k] != k:
                parent[k] = parent[parent[k]]; k = parent[k]
            return k
        def union(a, b):
            a, b = find(a), find(b)
            if a != b: parent[max(a, b)] = min(a, b)
        for k in sorted(alive):
            s = seeds_of(k)
            if not s:
                continue
            for l in context_edges(comp, s, groups_final, L['context_hops']):
                for j in seed_owner.get(l, ()):
                    union(k, j)
            if k[0] == 'relation':
                for w in rel_items[k[1]]['dep']:
                    if ('way', w) in alive: union(k, ('way', w))
        for grp in unions:
            live = [k for k in grp if k in alive]
            for a in live[1:]:
                union(live[0], a)
        clusters = collections.defaultdict(list)
        for k in alive:
            clusters[find(k)].append(k)
        # --- prove every cluster against the same state
        results, merges = {}, []
        for root in sorted(clusters):
            members = sorted(clusters[root])
            ways = [i for k, i in members if k == 'way']
            rels = [i for k, i in members if k == 'relation']
            changes, unc = {}, set()
            for w in ways:
                changes.update(way_items[w]['changes']); unc |= way_items[w]['uncertain']
            narrowing_rels = [r for r in rels if rel_items[r]['needs']]
            cl = {'members': members, 'edge_changes': changes, 'uncertain': unc, 'ways': set(ways), 'relations': set(rels),
                  'seeds': sorted({l for k in members for l in seeds_of(k)}),
                  'groups_narrowing': [g for r in narrowing_rels for g in rel_items[r]['groups']]}
            ck = tuple(members)
            hit = cache.get(ck)
            if hit is not None and hit['round_state'] == (frozenset(alive_ways & hit['ways_seen']),
                                                          frozenset(touching(hit['seen']))):
                results[root] = hit['result']
                continue
            try:
                if not changes and not narrowing_rels:
                    proof, seen = exact_context(comp, cl, S, L)
                else:
                    if not cl['seeds']:
                        raise Blocked('SR-12', 'no context seeds', None)
                    proof, seen = prove_cluster(comp, cl, S, L)
                res = ('ACCEPTED', proof, None)
            except MergeNeeded as m:
                merges.append(sorted(set(members) | set(m.items)))
                continue
            except Blocked as b:
                seen = getattr(b, 'seen', set())
                res = ('REJECTED', getattr(b, 'proof', None), b)
            ways_seen = {comp._sr_by_label[l]['way'] for l in seen}
            cache[ck] = {'result': res, 'seen': seen, 'ways_seen': ways_seen,
                         'round_state': (frozenset(alive_ways & ways_seen), frozenset(touching(seen)))}
            results[root] = res
        if merges:
            unions.extend(merges)
            continue
        rejected = [root for root in sorted(results) if results[root][0] == 'REJECTED']
        if not rejected:
            break
        gone = set()
        for root in rejected:
            st, proof, b = results[root]
            members = sorted(clusters[root])
            rejected_log.append({'members': [list(k) for k in members], 'status': 'REJECTED', 'round': rounds,
                                 'rule': b.rule, 'reason': b.reason, 'missing_evidence': b.missing, 'proof': proof,
                                 'class': blocker_class(b)})
            for k in members:
                gone.add(k)
                info = {'status': 'BLOCKED', 'rule': b.rule, 'reason': 'cluster: ' + b.reason,
                        'missing_evidence': b.missing, 'round': rounds, 'class': blocker_class(b)}
                report['ways' if k[0] == 'way' else 'relations'][k[1]] = info
        alive -= gone
        # No separate dependency cascade is needed: a relation is always unioned with every live
        # way item its candidate relied on (dep), so both are rejected together, and any other
        # item whose context meets a rejected item sees it as unresolved in the next round.
    accepted_w, accepted_r = {}, {}
    for root in sorted(clusters):
        st, proof, _ = results[root]
        members = sorted(clusters[root])
        report['clusters'].append({'members': [list(k) for k in members], 'status': 'ACCEPTED', 'proof': proof, 'round': rounds})
        for kind, i in members:
            (accepted_w if kind == 'way' else accepted_r)[i] = proof
    report['clusters'].extend(rejected_log)
    report['fixpoint'] = {'rounds': rounds, 'merges': [[list(k) for k in g] for g in unions]}
    _flush(comp)
    # 4. apply accepted results to the ledger (rows retained exactly once)
    acc_rows = []
    for w, proof in sorted(accepted_w.items()):
        it = way_items[w]; row = it['row']
        row['status'] = 'RESOLVED_SR_ACCESS_NARROWED'
        combos = sorted({(PROFILE_NAME[b], 'forward' if comp._sr_by_label[l]['i1'] > comp._sr_by_label[l]['i0'] else 'backward')
                         for l, b in it['uncertain']})
        ctx = {'context_sha256': proof.get('context_sha256')}
        row['sr'] = {'rules': it['rules'] + ['SR-12'], 'source_refs': comp.ways[w][0],
                     'keys': [resolution_key('way', w, vers('way', w), pbf_sha256, ctx, rl, p, d, proof.get('time_scope_sha256'))
                              for rl in it['rules'] + ['SR-12'] for p, d in combos],
                     'edge_changes': {l: {'original': list(a), 'original_rules': b, 'candidate': list(c), 'candidate_rules': d}
                                      for l, (a, b, c, d) in sorted(it['changes'].items())},
                     'uncertain': sorted([l, b] for l, b in it['uncertain']),
                     'proof': proof}
        acc_rows.append(row)
        report['ways'][w] = {'status': 'ACCEPTED', 'rules': row['sr']['rules']}
    for r, proof in sorted(accepted_r.items()):
        it = rel_items[r]; row = it['row']
        comp.groups.extend(it['groups'])
        rl = sorted({'SR-03' if s['value'].startswith('no_') else 'SR-04' for s in it['statuses']} | ({'SR-12'} if it['needs'] or it['dep'] else set()))
        ctx = {'context_sha256': proof.get('context_sha256')} if proof.get('context_sha256') else {'groups': it['groups']}
        profs = sorted({s['profile'] for s in it['statuses']}) or ['all']
        row['status'] = 'RESOLVED_SR_RELATION'
        row['sr'] = {'rules': rl, 'statuses': it['statuses'], 'proof': proof, 'previous_errors': row.get('errors', []),
                     'keys': [resolution_key('relation', r, vers('relation', r), pbf_sha256, ctx, x, p, 'all',
                                             proof.get('time_scope_sha256', 'all')) for x in rl for p in profs]}
        row['profiles'] = it['statuses']
        row['errors'] = []
        acc_rows.append(row)
        comp.relation_results[r] = row
        report['relations'][r] = {'status': 'ACCEPTED', 'rules': rl}
    ids = {id(x) for x in acc_rows}
    comp.blockers[:] = [x for x in comp.blockers if id(x) not in ids]
    for row in comp.blockers:
        key = row['id']
        info = report['ways'].get(key) if row['kind'] == 'way' else report['relations'].get(key) if row['kind'] == 'relation' else None
        if info:
            row['sr_attempt'] = info
    report['counts'] = {
        'ways_accepted': len(accepted_w), 'relations_accepted': len(accepted_r),
        'ways_blocked': sum(1 for v in report['ways'].values() if v['status'] == 'BLOCKED'),
        'relations_blocked': sum(1 for v in report['relations'].values() if v['status'] == 'BLOCKED'),
        'clusters': len(report['clusters']),
        'clusters_rejected': sum(1 for c in report['clusters'] if c['status'] == 'REJECTED'),
        'fixpoint_rounds': rounds}
    return report


PROFILE_NAME = {1: 'motorcar', 2: 'motorcycle'}


def blocker_class(b):
    """MAP-SR-009 classes: implementation limit, evidence gap, confirmed data defect."""
    r = (b.reason or '')
    if any(x in r for x in ('budget', 'limit exhausted', 'enumeration limit', 'round limit')):
        return 'IMPLEMENTATION_DEFECT_OR_LIMIT'
    if any(x in r for x in ('absent from pinned extract', 'incomplete source', 'missing source node', 'member way absent')):
        return 'EVIDENCE_GAP'           # absent from the extract: missing evidence, not a proven defect (VC-05)
    if any(x in r for x in ('via not incident', 'missing via', 'unbound member role', 'unsupported restriction',
                            'credible lane alignments disagree', 'no exact lane alignment', 'non-way from/to',
                            'repeated via-way')):
        return 'CONFIRMED_DATA_DEFECT'
    return 'EVIDENCE_GAP'
