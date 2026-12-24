"""Candidate replacement for siec.shortcuts (NTG1/NTO1 unchanged).
Internal Dijkstra state retains incoming way at restricted nodes. Boundary context
still absent in NTO1, so this alone is not a semantic acceptance of overlays.
"""
import heapq

def shortcuts(out, restr, ws, entry, exits):
    start = (entry, None)
    best = {start: 0.0}
    feat = {start: 0}
    done = set()
    res = {}
    seq = 0
    q = [(0.0, seq, start)]
    while q:
        g, _, state = heapq.heappop(q)
        if state in done:
            continue
        done.add(state)
        u, wi = state
        if u in exits and u not in res:
            res[u] = (g, feat[state])
            if len(res) == len(exits):
                break
        eu = out[u]
        if not eu:
            continue
        wu = ws[u]
        for k, e in enumerate(eu):
            if e[0] or e[1]:
                continue
            w = wu[k]
            if w is None:
                continue
            if wi is not None and not allowed(restr, u, wi, e[10]):
                continue
            v = e[2]
            nxt = (v, e[10] if restr.get(v) else None)
            ng = g + w
            if ng < best.get(nxt, 1e30):
                best[nxt] = ng
                feat[nxt] = feat[state] | feature(e)
                seq += 1
                heapq.heappush(q, (ng, seq, nxt))
    return res

# Same helper semantics as existing siec.py. These two bindings are replaced by
# siec.py's own helpers when just the function is integrated.
def allowed(restr, node, way_in, way):
    if way_in is None:
        return True
    for fr, to, kind in restr.get(node, ()):
        if fr != way_in:
            continue
        if kind == 1 and to == way:
            return False
        if kind == 2 and to != way:
            return False
    return True

def feature(e):
    # Standalone harness only; patch uses the original siec.feature.
    return 0
