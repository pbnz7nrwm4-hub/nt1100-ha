"""Source-only incidence closure for NI-AM-03 (no proof admission).

Every raw node reference and typed relation membership is included, including
closed ways and unsupported semantics. This is a conservative connectivity
superset, not a cut criterion for connected exterior paths. No candidate mask,
distance, radius, or current reachability is used. Missing objects are retained
as typed vertices. An open reference cannot support a positive certificate.
"""
from array import array
from collections import Counter
import hashlib
import xml.etree.ElementTree as ET

KINDS = {"node": 0, "way": 1, "relation": 2}


def source_components(path, targets, charge=lambda n: None):
    indexes = [{}, {}, {}]
    parent = array("i")
    rank = bytearray()
    defined = bytearray()

    def vertex(kind, oid):
        ids = indexes[kind]
        i = ids.get(oid)
        if i is None:
            i = len(parent)
            ids[oid] = i
            parent.append(i)
            rank.append(0)
            defined.append(0)
        return i

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def join(a, b):
        a, b = root(a), root(b)
        if a == b:
            return
        if rank[a] < rank[b]:
            a, b = b, a
        parent[b] = a
        if rank[a] == rank[b]:
            rank[a] += 1

    top = None
    for event, elem in ET.iterparse(path, events=("start", "end")):
        if top is None:
            top = elem
        if event != "end" or elem.tag not in KINDS:
            continue
        kind = KINDS[elem.tag]
        oid = int(elem.attrib["id"])
        refs = ([(0, int(x.attrib["ref"])) for x in elem.findall("nd")] if kind == 1
                else [(KINDS[x.attrib["type"]], int(x.attrib["ref"])) for x in elem.findall("member")]
                if kind == 2 else [])
        charge(1 + len(refs))
        i = vertex(kind, oid)
        if defined[i]:
            raise ValueError(f"duplicate object {elem.tag}/{oid}")
        defined[i] = 1
        for rk, ref in refs:
            join(i, vertex(rk, ref))
        top.remove(elem)
        elem.clear()

    # Each target is a typed source object. Keep missing targets explicit.
    targets = sorted(set(targets))
    selected = {}
    for kind, oid in targets:
        i = indexes[KINDS[kind]].get(oid)
        selected[(kind, oid)] = None if i is None else root(i)
    roots = set(selected.values()) - {None}
    stats = {r: [Counter(), Counter(), hashlib.sha256()] for r in roots}
    for kind, ids in enumerate(indexes):
        for oid in sorted(ids):
            i = ids[oid]
            charge(1)
            r = root(i)
            if r in stats:
                counts, missing, dig = stats[r]
                counts[kind] += 1
                if not defined[i]:
                    missing[kind] += 1
                dig.update(f"{kind}:{oid}:{int(defined[i])}\\n".encode())
    components = {}
    result = {}
    for (kind, oid), r in selected.items():
        key = f"{kind}/{oid}"
        if r is None:
            result[key] = None
            continue
        counts, missing, dig = stats[r]
        h = dig.hexdigest()
        result[key] = h
        components[h] = {"vertices": {k: counts[v] for k, v in KINDS.items()},
                         "undefined": {k: missing[v] for k, v in KINDS.items()}}
    return {"targets": result, "components": components,
            "total_vertices": len(parent), "source_only": True}
