"""AM01 (D-MPF-20261211-03): bounded regional source/IR representation, resolver side.

A regional NI problem is a FRAGMENT of the pinned region, never the region and never a radius:

  * context C: the least set of directed source occurrences that contains every seed and obligation and is
    closed under the dependency fixpoint ni_proof.exterior_closure (restriction patterns, variable reach
    over correlation components, non-identical boundary occurrences);
  * boundary B: every source occurrence incident to a node of C that is not in C;
  * every node of C is COMPLETE: every way of the pinned region through it is in the fragment, so B is the
    exact set of exits and entries of C (exact boundary correspondence);
  * beyond B the region is the EXTERIOR: identical in source and candidate as far as the proof can observe
    (B is an identity summary, no pattern or variable of the scope reaches it), bound by digest to the pinned
    XML, the regional IR and the accepted regional IR gate.

Exact junction cuts: the local XML holds the fragment ways, every way through any of their nodes (ring) and
every restriction relation touching them, copied byte for byte from the pinned XML, so the pinned compiler
(osm_graph2 via ni_source.SourceModel) cuts the fragment ways exactly as in the region.  Occurrences,
uncertainty domains and relations are derived only for fragment ways whose relations are complete.

Inputs are read without materialising the region: elements by binary search in the (type, id)-sorted XML,
incidence from the charged XmlIndex way references, IR edges by one streamed decompression per file using the
compiler way order.  Every step is charged to the cluster ledger of the caller.  This module decides nothing
about admission; operator/ni_xml.py re-derives the fragment independently from the pinned bytes.
"""
import bisect
import collections
import copy
import json
import os
import re
import zlib
from pathlib import Path

import ni_proof as NP

EXTERIOR_SCHEMA = NP.EXTERIOR_SCHEMA
# an element start tag of the (type, id)-sorted OSM XML; '<' is always escaped inside attribute values and text, so
# every match is a real top-level element start, whatever the indentation (osmium: two spaces, none in fixtures)
_ELEM = re.compile(rb'<(node|way|relation) id="(\d+)"')
_KINDS = ('node', 'way', 'relation')
_RANK = {b'node': 0, b'way': 1, b'relation': 2}
PROBE = 8192


# the accepted regional IR gate the exterior is bound to (RUN2 result package, listed in its SHA256SUMS; restated
# independently by the checker in operator/ni_xml_fragment.py)
ACCEPTED_IR_GATE = {'run': '20261211T181209Z-8fa22614',
                    'ir_gate_sha256': 'cd8335cb5be5dfb15b67fa1832ec3df805289d4db7df422345e2c2615b321ab7'}


# the effects of a source variable the regional compile emits (ni_source: access mode of an occurrence, a restriction group)
VARIABLE_OPS = ('mode', 'group')


class FragmentError(Exception):
    """A fragment cannot be represented exactly (typed status, fail closed).  relations: the restriction relations
    that make it so (not representable / not resolvable), when that is the reason."""
    def __init__(self, status, predicate, detail='', relations=()):
        super().__init__(f'{status}:{predicate}:{detail}')
        self.status, self.predicate, self.detail = status, predicate, detail
        self.relations = list(relations)


# ------------------------------------------------------------------ pinned XML elements
class XmlElements:
    """Element bytes by (kind, id) in an osmium (type, id)-sorted OSM XML, by binary search over file offsets.
    A missing element is reported, never guessed; every probe is charged."""

    def __init__(self, path, take):
        self.path = str(path)
        self.f = open(self.path, 'rb')
        self.size = os.fstat(self.f.fileno()).st_size
        self.take = take
        self.bytes_read = 0
        self.probes = 0

    def close(self):
        self.f.close()

    def _read(self, off, n):
        self.f.seek(off)
        b = self.f.read(n)
        self.bytes_read += len(b)
        return b

    def _next(self, off):
        pos, n = max(0, off - 1), 1024
        while pos < self.size:
            b = self._read(pos, n)
            m = _ELEM.search(b)
            if m and m.end() < len(b):
                return pos + m.start(), _RANK[m.group(1)], int(m.group(2))
            if len(b) < n:
                return None
            pos += len(b) - 64
            n = min(n * 4, 1 << 20)
        return None

    def find(self, kind, oid):
        key = (_KINDS.index(kind), int(oid))
        lo, hi = 0, self.size
        while lo < hi:
            mid = (lo + hi) // 2
            self.probes += 1
            self.take(1)
            e = self._next(mid)
            if e is None or (e[1], e[2]) >= key:
                hi = mid
            else:
                lo = mid + 1
        e = self._next(lo)
        if e is None or (e[1], e[2]) != key:
            return None
        return self._element(e[0], kind)

    def _element(self, start, kind):
        n = PROBE
        while True:
            b = self._read(start, n)
            gt = b.find(b'>')
            if gt > 0:
                if b[gt - 1:gt] == b'/':
                    return b[:gt + 1]
                close = b'</' + kind.encode() + b'>'
                j = b.find(close, gt)
                if j > 0:
                    return b[:j + len(close)]
            if start + len(b) >= self.size:
                raise FragmentError('INCOMPLETE_SOURCE', 'fragment.xml_element_unterminated', f'{kind} at {start}')
            n *= 2


# ------------------------------------------------------------------ regional IR records
def _stream(path, take):
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    with open(path, 'rb') as f:
        while True:
            c = f.read(1 << 20)
            if not c:
                break
            take(1)
            out = d.decompress(c)
            if out:
                yield out
    tail = d.flush()
    if tail:
        yield tail


class IrSlice:
    """Edge records of chosen ways from ir-graph.json.gz + ir-full.json.gz (compiler way order), plus the
    IR's own top-level metadata (access_rules, conditions, coverage, groups, source).  One streamed pass per
    file and request; only chunks whose way range contains a wanted way are parsed record by record."""
    REC_START = b'{"access_mask":'
    WAY_END = re.compile(rb'"way":(\d+)\}')

    def __init__(self, build_dir, take):
        self.b = Path(build_dir)
        self.take = take
        self.graph, self.full = {}, {}           # way -> [records]
        self.meta = None
        self.groups = None
        self.bytes = 0
        self.records_examined = 0

    def _scan(self, name, wanted, out, tail_json):
        want = sorted(wanted)
        buf = b''
        phase = 0
        meta = None
        tail = []
        for chunk in _stream(self.b / name, self.take):
            self.bytes += len(chunk)
            if phase == 2:
                if tail_json:
                    tail.append(chunk)
                continue
            buf += chunk
            if phase == 0:
                i = buf.find(b'"edges":[')
                if i < 0:
                    continue
                meta = json.loads(buf[:i].rstrip(b',') + b'}')
                buf = buf[i + len(b'"edges":['):]
                phase = 1
            end = buf.find(b'}],"groups":')
            if end >= 0:
                self._records(buf[:end + 1], want, out)
                rest = buf[end + 2:]
                if tail_json:
                    tail.append(rest)
                buf = b''
                phase = 2
                continue
            cut = buf.rfind(b',' + self.REC_START)
            if cut > 0:
                self._records(buf[:cut], want, out)
                buf = buf[cut + 1:]
        if phase != 2:
            raise FragmentError('INCOMPLETE_SOURCE', 'fragment.ir_layout', name)
        top = json.loads(b'{' + b''.join(tail)[1:]) if tail_json else None
        return meta, top

    def _records(self, part, want, out):
        """part: complete records separated by commas.  Windows of about 64 KiB aligned to record starts; a
        window is parsed record by record only if its way range (compiler order) holds a wanted way."""
        if not part or not want:
            return
        pos = 0
        while pos < len(part):
            nxt = part.find(self.REC_START, pos + 65536)
            end = len(part) if nxt < 0 else nxt - 1
            win = part[pos:end]
            pos = end + 1
            self.take(1)
            first = self.WAY_END.search(win)
            k = win.rfind(b'"way":')
            if first is None or k < 0:
                raise FragmentError('INCOMPLETE_SOURCE', 'fragment.ir_layout', 'records')
            lo, hi = int(first.group(1)), int(win[k + 6:win.find(b'}', k)])
            i = bisect.bisect_left(want, lo)
            if i == len(want) or want[i] > hi:
                continue
            wanted = set(want[i:bisect.bisect_right(want, hi)])
            for m in self.WAY_END.finditer(win):
                self.records_examined += 1
                self.take(1)
                w = int(m.group(1))
                if w in wanted:
                    s = win.rfind(self.REC_START, 0, m.start())
                    out[w].append(json.loads(win[s:m.end()]))

    def load(self, ways):
        """Make sure the records of every way in `ways` are held (a way the IR has no edge of has none)."""
        miss = set(ways) - set(self.graph)
        if not miss:
            return
        g, f = collections.defaultdict(list), collections.defaultdict(list)
        meta, top = self._scan('ir-graph.json.gz', miss, g, self.meta is None)
        if self.meta is None:
            self.meta = dict(meta, groups=top['groups'], source=top.get('source'))
        self._scan('ir-full.json.gz', miss, f, False)
        for w in miss:
            self.graph[w], self.full[w] = g.get(w, []), f.get(w, [])

    def edges(self, ways):
        """Candidate edges (joined graph + full record, as operator/ni_xml.visit_ordered_candidate_ir)."""
        self.load(ways)
        out = []
        for w in sorted(ways):
            full = {r['label']: r for r in self.full[w]}
            if len(full) != len(self.full[w]) or len(full) != len(self.graph[w]):
                raise FragmentError('INCOMPLETE_SOURCE', 'fragment.ir_sidecar', f'way {w}')
            for gr in self.graph[w]:
                fr = full.get(gr['label'])
                if fr is None or any(fr[k] != gr[k] for k in ('way', 'i0', 'i1', 'from', 'to', 'length_m', 'access_mask', 'destination_mask')):
                    raise FragmentError('INCOMPLETE_SOURCE', 'fragment.ir_sidecar', gr['label'])
                out.append({'label': gr['label'], 'way': gr['way'], 'i0': gr['i0'], 'i1': gr['i1'], 'from': gr['from'], 'to': gr['to'],
                            'length_m': gr['length_m'], 'access_mask': gr['access_mask'], 'destination_mask': gr['destination_mask'],
                            'road_class': fr['road_class'], 'flags': fr['flags'] & 1, 'surface': fr['surface'],
                            'shape_e6': [list(x) for x in fr['shape_e6']]})
        return out


# ------------------------------------------------------------------ fragment
class _Budget:
    """ni_proof budget view of the cluster ledger (the same counters, the same caps)."""
    def __init__(self, take):
        self.take = take

    def charge(self, kind, k=1):
        self.take(kind, k)


def incidence(idx, nodes, take):
    """{node: {ways of the pinned region through it}} for every node in `nodes` (one charged pass over the
    XmlIndex way references)."""
    nodes = set(nodes)
    inc = {n: set() for n in nodes}
    take('transition_checks', len(idx.way_refs))
    for w, refs in idx.way_refs.items():
        if not nodes.isdisjoint(refs):
            for n in nodes.intersection(refs):
                inc[n].add(w)
    return inc


def _key_nodes(idx, rid, take=None):
    """Nodes where a restriction pattern of a relation can branch: its node members, the nodes shared by two
    of its member ways and every node of a via way (ONLY_* / dead alternatives leave there).  take: charged with the
    work of the pairwise intersections and of the via ways, every call (repeated work counts again)."""
    mem = idx.rels[rid]['members']
    out = {ref for typ, ref, role in mem if typ == 'node'}
    ws = [ref for typ, ref, role in mem if typ == 'way' and ref in idx.way_refs]
    if take is not None:
        take('transition_checks', len(mem) + max(len(ws) - 1, 1) * sum(len(idx.way_refs[w]) for w in ws) +
             sum(len(idx.way_refs[ref]) for typ, ref, role in mem if typ == 'way' and role == 'via' and ref in idx.way_refs))
    for i, a in enumerate(ws):
        for b in ws[i + 1:]:
            if a != b:
                out |= set(idx.way_refs[a]) & set(idx.way_refs[b])
    for typ, ref, role in mem:
        if typ == 'way' and role == 'via' and ref in idx.way_refs:
            out |= set(idx.way_refs[ref])
    return out


def _relation_needs(idx, rid, W, inc, take=None):
    """Ways a relation's patterns may use that are not yet fragment ways: its member ways and every way through
    a node where its patterns can branch.  Empty = the relation can be compiled exactly inside the fragment."""
    mem = idx.rels[rid]['members']
    need = {ref for typ, ref, role in mem if typ == 'way'} - W
    if need:
        return need
    for n in _key_nodes(idx, rid, take):
        if n not in inc:
            return {ref for typ, ref, role in mem if typ == 'way'} | {-1}
        need |= inc[n] - W
    return need


def _local_xml(path, els, nodes, ways, rels):
    parts = [b"<?xml version='1.0' encoding='UTF-8'?>\n<osm version=\"0.6\" generator=\"apex-map-ni-fragment\">\n"]
    for kind, ids in (('node', nodes), ('way', ways), ('relation', rels)):
        for i in sorted(ids):
            e = els.find(kind, i)
            if e is None:
                raise FragmentError('INCOMPLETE_SOURCE', 'fragment.element_missing', f'{kind}/{i}')
            parts.append(e + b'\n')
    parts.append(b'</osm>\n')
    Path(path).write_bytes(b''.join(parts))
    return sum(len(p) for p in parts)


def _restriction(r):
    """osm_graph2.read_xml keeps exactly the relations whose type starts with 'restriction'."""
    return dict(r['tags']).get('type', '').startswith('restriction')


def _blocked_reach(idx, rid, take=None):
    """Conservative reach of a relation that cannot be represented (no credible interpretation, unknown
    row, unsupported rule): every occurrence of a member way and every occurrence at a node where any
    interpretation of it could branch.  A scope whose context or boundary meets it stays blocked."""
    mem = idx.rels[rid]['members']
    return ({ref for typ, ref, role in mem if typ == 'way'}, _key_nodes(idx, rid, take))


class Fragment:
    """The union fragment of one dependency cluster: the provisional ni_proof model of its complete part and
    the relations that cannot be represented (typed, with their conservative reach).  scope() derives the
    problem of one scope: the dependency fixpoint of its own seeds inside the union (monotone, so it is
    contained in the union context, whose nodes are complete)."""

    def __init__(self, M, src, cand, C, blocked, regional, report, start, end, unresolved=None):
        self.M, self.src, self.cand, self.C = M, src, cand, C
        self.blocked, self.regional, self.report = blocked, regional, report
        self.unresolved = dict(unresolved or {})
        self.start, self.end = start, end
        self._tcs = None
        nodes = NP.context_nodes(M, C)
        by_node = self._by_node = NP.adjacency(M)       # built (and charged by build()) once for every scope
        self.rim = C | {l for n in nodes for l in by_node[n]}
        self.complete_nodes = set(nodes)
        self.rim_ways = {M['occ'][l]['way'] for l in self.rim}

    def scope(self, seeds, take, max_edges=6000):
        """(base problem of the scope, its context size) or FragmentError (typed)."""
        budget = _Budget(take)
        M = self.M
        seeds = set(seeds)
        miss = sorted(seeds - set(M['occ']))
        if miss:
            raise FragmentError('INCOMPLETE_DOMAIN', 'domain.seeds', str(miss[:5]))
        if self._tcs is None:
            self._tcs = NP.time_classes(M, budget)
        C = NP.exterior_closure(M, seeds, self._tcs, budget)
        if not C <= self.C:
            raise FragmentError('INCOMPLETE_BOUNDARY', 'boundary.fragment_not_monotone', str(sorted(C - self.C)[:5]))
        if len(C) > max_edges:
            raise FragmentError('INCOMPLETE_BOUNDARY', 'boundary.budget', str(len(C)))
        nodesC = NP.context_nodes(M, C)
        by_node = self._by_node
        B = {l for n in nodesC for l in by_node[n]} - C
        rim = C | B
        rim_ways = {M['occ'][l]['way'] for l in rim}
        rim_nodes = {M['occ'][l][k] for l in rim for k in ('from', 'to')}
        hits = []
        for rid in sorted(set(self.blocked) | set(self.unresolved)):
            b = self.blocked.get(rid) or self.unresolved[rid]
            take('transition_checks', 1)
            if set(b['ways']) & rim_ways or set(b['nodes']) & rim_nodes:
                hits.append(rid)
        if hits:
            first = self.blocked.get(hits[0]) or self.unresolved[hits[0]]
            detail = '; '.join('relation %d: %s' % (r, (self.blocked.get(r) or self.unresolved[r])['detail']) for r in hits)
            raise FragmentError(first['status'], first['predicate'], detail[:900], relations=hits)
        # the assembly walks every container of the union fragment once (and copies the rim): charged per scope
        take('transition_checks', _size({'source': self.src, 'candidate': self.cand}) + len(M['occ']) + 2 * len(rim))
        return _assemble(M, self.src, self.cand, C, B, nodesC, rim, self.regional, self.start, self.end), len(C)


def build(idx, xml, build_dir, seeds, core_ways, start, end, tz, L, workdir, regional, envelope, *, ir=None, max_rounds=8,
          max_edges=6000):
    """The union fragment of one dependency cluster (Fragment).  seeds: every seed label of the cluster's
    scopes; core_ways: the typed dependency closure ways.  regional: the exterior binding digests.
    Raises FragmentError / ni_source.Unsupported / NIBlock (typed, fail closed)."""
    import ni_source as NS
    take = L.take
    one = lambda n=1: take('transition_checks', n)          # noqa: E731
    budget = _Budget(take)
    els = XmlElements(xml, one)
    irs = ir if ir is not None else IrSlice(build_dir, one)
    workdir = Path(workdir)
    workdir.mkdir(mode=0o700, parents=True, exist_ok=True)
    W = set(core_ways) | {int(l.split(':')[0]) for l in seeds}
    rounds = []
    try:
        for rnd in range(1, max_rounds + 1):
            unknown = sorted(w for w in W if w not in idx.way_refs)
            if unknown:
                raise FragmentError('INCOMPLETE_SOURCE', 'fragment.way_not_in_source', str(unknown[:5]))
            nodesW = set()
            for w in W:
                nodesW.update(idx.way_refs[w])
            inc = incidence(idx, nodesW, take)
            ring = set().union(*inc.values()) | W
            one(len(idx.rels))
            rels = {rid for rid, r in idx.rels.items() if _restriction(r) and
                    any((typ == 'way' and ref in ring) or (typ == 'node' and ref in nodesW) for typ, ref, role in r['members'])}
            # the complete incidence of every node where a pattern of these relations can branch (a via node off the
            # fragment ways included), so that a relation is never left pending for want of an incidence
            knodes = set()
            for rid in rels:
                knodes |= _key_nodes(idx, rid, take)
            knodes -= set(inc)
            if knodes:
                inc.update(incidence(idx, knodes, take))
                ring |= set().union(*[inc[n] for n in knodes])
            extra = {ref for rid in rels for typ, ref, role in idx.rels[rid]['members'] if typ == 'way'} - ring
            extra &= set(idx.way_refs)
            local_ways = ring | extra
            local_nodes = set()
            for w in local_ways:
                local_nodes.update(idx.way_refs[w])
            local_nodes |= {ref for rid in rels for typ, ref, role in idx.rels[rid]['members'] if typ == 'node'}
            lx = workdir / ('fragment-%02d.osm' % rnd)
            size = _local_xml(lx, els, local_nodes, local_ways, rels)
            one(len(local_nodes) + len(local_ways) + len(rels))
            S = NS.SourceModel(str(lx), start, end, tz)
            S.charge = take
            S.build_occurrences(ways=W)
            pending = {rid: _relation_needs(idx, rid, W, inc, take) for rid in sorted(rels)}
            blocked = {}
            for rid in sorted(rid for rid, nd in pending.items() if not nd):
                try:
                    S.build_relations(rels={rid})
                except NS.Unsupported as e:
                    S.relations.pop(str(rid), None)
                    ways_r, nodes_r = _blocked_reach(idx, rid, take)
                    blocked[rid] = {'status': e.status, 'predicate': e.predicate, 'detail': str(e.detail)[:300],
                                    'ways': sorted(ways_r), 'nodes': sorted(nodes_r)}
            built = {rid for rid, nd in pending.items() if not nd} - set(blocked)
            src = S.source()
            cand_edges = irs.edges(W)
            edge_labels = {e['label'] for e in cand_edges}
            meta = irs.meta
            cgroups = [g for g in meta['groups'] if all(l in edge_labels for p in g['patterns'] for l in p)]
            cand = {'edges': sorted(cand_edges, key=lambda e: e['label']),
                    'access_rules': [r for r in meta['access_rules'] if r['edge'] in edge_labels],
                    'groups': cgroups, 'conditions': meta['conditions'], 'coverage': meta['coverage']}
            # the provisional model only feeds the dependency fixpoint: its ways are complete fragment ways, except
            # relation members the pinned compiler emits no occurrence for (not routable), declared unrouted
            routed = {o['way'] for o in src['occurrences'].values()}
            prov = {'schema': NP.SCHEMA_PROBLEM, 'pins': {}, 'scope': {'id': 'fragment', 'seeds': sorted(seeds)},
                    'source': src, 'candidate': cand,
                    'exterior': {'schema': EXTERIOR_SCHEMA, 'context': sorted(src['occurrences']), 'complete_nodes': [], 'partial_ways': [],
                                 'unrouted_ways': sorted(int(w) for w in src['ways'] if int(w) not in routed),
                                 'regional': dict(regional), 'summary': NP.EXTERIOR_SUMMARY}}
            missing_seeds = sorted(set(seeds) - set(src['occurrences']))
            if missing_seeds:
                raise FragmentError('INCOMPLETE_DOMAIN', 'domain.seeds', str(missing_seeds[:5]))
            one(_size(prov))                                   # NP.load + the digest of the source: one walk of every container
            M = _model(prov, start, end, envelope)
            tcs = NP.time_classes(M, budget)
            C = NP.exterior_closure(M, set(seeds), tcs, budget)
            if len(C) > max_edges:
                raise FragmentError('INCOMPLETE_BOUNDARY', 'boundary.budget', str(len(C)))
            nodesC = NP.context_nodes(M, C)
            one(2 * len(M['occ']))                              # adjacency here and the one the Fragment keeps
            by_node = NP.adjacency(M)
            B = {l for n in nodesC for l in by_node[n]} - C
            rim = C | B
            rim_nodes = nodesC | {M['occ'][l][k] for l in B for k in ('from', 'to')}
            rim_ways = {M['occ'][l]['way'] for l in rim}
            need = set()
            for n in sorted(nodesC):
                need |= inc[n] - W
            for rid in sorted(rels - built - set(blocked)):
                mways = {ref for typ, ref, role in idx.rels[rid]['members'] if typ == 'way'}
                if _key_nodes(idx, rid, take) & rim_nodes or mways & rim_ways:
                    need |= {w for w in pending[rid] if w > 0} | (mways - W)
            need &= set(idx.way_refs)
            rounds.append({'round': rnd, 'ways': len(W), 'ring': len(ring), 'relations': len(rels), 'built_relations': len(built),
                           'blocked_relations': len(blocked), 'context': len(C), 'boundary': len(B), 'grow': len(need),
                           'local_xml_bytes': size})
            if need - W:
                W |= need
                continue
            # a relation still pending here has a member way outside the pinned region (or no incidence): it cannot
            # be compiled exactly; a scope whose boundary meets its conservative reach stays blocked
            unresolved = {}
            for rid in sorted(rels - built - set(blocked)):
                ways_r, nodes_r = _blocked_reach(idx, rid, take)
                if ways_r & rim_ways or nodes_r & rim_nodes:
                    unresolved[rid] = {'status': 'INCOMPLETE_SOURCE', 'predicate': 'fragment.relation_unresolved',
                                       'detail': 'pending %s' % sorted(pending[rid])[:5], 'ways': sorted(ways_r), 'nodes': sorted(nodes_r)}
            rep = {'rounds': rounds, 'xml_probes': els.probes, 'xml_bytes_read': els.bytes_read,
                   'ir_bytes_decompressed': irs.bytes, 'ir_records_examined': irs.records_examined,
                   'blocked_relations': {str(r): {k: b[k] for k in ('status', 'predicate', 'detail')} for r, b in sorted(blocked.items())},
                   'unresolved_relations': {str(r): {k: b[k] for k in ('status', 'predicate', 'detail')} for r, b in sorted(unresolved.items())}}
            return Fragment(M, src, cand, C, blocked, regional, rep, start, end, unresolved)
        raise FragmentError('INCOMPLETE_BOUNDARY', 'boundary.fragment_rounds', json.dumps(rounds[-1:]))
    finally:
        els.close()


def _size(problem):
    """Number of records of a problem's containers (the work of one walk over them)."""
    s, c = problem['source'], problem['candidate']
    return sum(len(x) for x in (s['occurrences'], s['ways'], s['nodes'], s['groups'], s['variables'], c['edges'], c['access_rules'], c['groups']))


def _model(problem, start, end, envelope):
    """ni_proof model of a provisional fragment (no pins: only the dependency fixpoint uses it)."""
    pins = {k: None for k in NP.PINS}
    pins.update(spec_sha256=NP.SPEC_SHA256, source_sha256=NP.sha(problem['source']), coverage=[start, end])
    p = dict(problem, pins=pins)
    return NP.load(p, pins, envelope)


def problem(base, scope, pins, origin):
    """One scope's NI problem over a cluster fragment: the fragment's source, candidate and exterior, the
    scope's own identity and seeds (every seed is inside the declared context)."""
    return {'schema': NP.SCHEMA_PROBLEM, 'pins': pins, 'scope': scope, 'source': base['source'], 'candidate': base['candidate'],
            'context': {}, 'controls': [], 'origin': origin, 'exterior': base['exterior']}


def _compact(conds, refs):
    """Conditions a fragment references, in canonical content order (identical rows merged): (list, old -> new).
    A condition nothing in the problem references cannot change any predicate, but its boundaries would split
    every time class of the scope; the regional lists are therefore never copied whole."""
    rows = sorted({NP.sha(conds[c - 1]): conds[c - 1] for c in refs if c}.items())
    pos = {h: i + 1 for i, (h, _) in enumerate(rows)}
    return [copy.deepcopy(r) for _, r in rows], {c: pos[NP.sha(conds[c - 1])] for c in refs if c}


def _remap(c, m):
    return m[c] if c else 0


def _assemble(M, src, cand, C, B, nodesC, rim, regional, start, end):
    """The fragment problem: exactly C and its boundary, the relations / groups / variables reaching them (all
    inside C by the fixpoint), their ways and nodes, the matching candidate edges, rules and groups, and only
    the conditions these reference (canonically renumbered)."""
    occ = {l: copy.deepcopy(src['occurrences'][l]) for l in sorted(rim)}

    def touches(labs):
        return bool(set(labs) & rim)
    groups = [copy.deepcopy(g) for g in src['groups'] if touches(l for p in g['patterns'] for l in p)]
    variables = []
    for v in src['variables']:
        labs = set()
        for ps in v['effects'].values():
            for p in ps:
                # only the effects the source compile emits are carried over: a variable whose other effect (a dropped
                # group, a rule with a condition id of its own) the label cover below cannot see would silently leave
                # the fragment, and the fragment would prove what the whole source does not (review finding R1-F1)
                if p['op'] not in VARIABLE_OPS:
                    raise FragmentError('UNSUPPORTED_SEMANTICS', 'fragment.variable_op', f"{v['id']}:{p['op']}")
                if p['op'] == 'mode':
                    labs.add(p['occ'])
                else:
                    labs |= {x for pat in p['group']['patterns'] for x in pat}
        if labs & rim:
            variables.append(copy.deepcopy(v))
    rel_ids = {g['relation'] for g in groups} | {p['group']['relation'] for v in variables for ps in v['effects'].values()
                                                  for p in ps if p['op'] == 'group'}
    relations = {str(r): copy.deepcopy(src['relations'][str(r)]) for r in sorted(rel_ids)}
    way_ids = {o['way'] for o in occ.values()} | {ref for r in relations.values() for typ, ref, role in r['members'] if typ == 'way'}
    ways = {str(w): copy.deepcopy(src['ways'][str(w)]) for w in sorted(way_ids)}
    node_ids = set()
    for w in ways.values():
        node_ids.update(w['refs'])
    node_ids |= {ref for r in relations.values() for typ, ref, role in r['members'] if typ == 'node'}
    nodes = {str(n): list(src['nodes'][str(n)]) for n in sorted(node_ids)}
    labels_of_way = collections.defaultdict(set)
    for l, o in src['occurrences'].items():
        labels_of_way[o['way']].add(l)
    partial = sorted(w for w in way_ids if not labels_of_way[w] <= rim)
    unrouted = sorted(w for w in way_ids if not labels_of_way[w])
    vgroups = [p['group'] for v in variables for ps in v['effects'].values() for p in ps if p['op'] == 'group']
    srefs = {r[1] for o in occ.values() for r in o.get('rules', [])} | \
            {x[2] for o in occ.values() for x in o.get('physical_conditional', [])} | \
            {g['condition'] for g in groups + vgroups}
    sconds, smap = _compact(src['conditions'], srefs)
    for o in occ.values():
        o['rules'] = sorted([r[0], _remap(r[1], smap), r[2]] for r in o.get('rules', []))
        o['physical_conditional'] = [[x[0], x[1], _remap(x[2], smap)] for x in o.get('physical_conditional', [])]
    for g in groups + vgroups:
        g['condition'] = _remap(g['condition'], smap)
    source = {'nodes': nodes, 'ways': ways, 'relations': relations, 'occurrences': occ, 'groups': groups,
              'conditions': sconds, 'variables': variables, 'correlations': []}
    cedges = [copy.deepcopy(e) for e in cand['edges'] if e['label'] in rim]
    crules = [{k: r[k] for k in ('edge', 'mask', 'condition', 'effect')} for r in cand['access_rules'] if r['edge'] in rim]
    cgroups = [{k: copy.deepcopy(g[k]) for k in ('relation', 'condition', 'mask', 'kind', 'patterns')}
               for g in cand['groups'] if any(l in rim for p in g['patterns'] for l in p)]
    cconds, cmap = _compact(cand['conditions'], {r['condition'] for r in crules} | {g['condition'] for g in cgroups})
    for r in crules:
        r['condition'] = _remap(r['condition'], cmap)
    for g in cgroups:
        g['condition'] = _remap(g['condition'], cmap)
    candidate = {'edges': cedges, 'access_rules': crules, 'groups': cgroups, 'conditions': cconds, 'coverage': list(cand['coverage'])}
    exterior = {'schema': EXTERIOR_SCHEMA, 'context': sorted(C), 'complete_nodes': sorted(nodesC), 'partial_ways': partial,
                'unrouted_ways': unrouted, 'regional': dict(regional), 'summary': NP.EXTERIOR_SUMMARY}
    return {'source': source, 'candidate': candidate, 'exterior': exterior}
