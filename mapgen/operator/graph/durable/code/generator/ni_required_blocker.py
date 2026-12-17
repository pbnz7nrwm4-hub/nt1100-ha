"""Typed negative evidence for required ways only (NI-AM-03).

This module may refuse a required scope when a pinned source way has
unrepresentable lane/physical semantics. It never grants access, proves
external irrelevance, or supplies a positive certificate.
"""
import xml.etree.ElementTree as ET
import osm_graph2 as OG
from conditional import Conditions

KINDS = {"UNMODELED_PHYSICAL_LIMIT", "UNMODELED_LANE_ACCESS"}


def propose(xml, wanted, coverage, tz, ledger):
    wanted = set(wanted)
    out = {}
    compiler = OG.Compiler({}, {}, {}, {}, Conditions(*coverage, tz))
    root = None
    for event, elem in ET.iterparse(xml, events=("start", "end")):
        if root is None:
            root = elem
        if event != "end" or elem.tag not in ("node", "way", "relation"):
            continue
        ledger.take("transition_checks")
        if elem.tag == "way" and int(elem.attrib["id"]) in wanted:
            w = int(elem.attrib["id"])
            if w in out:
                raise ValueError("duplicate requested way")
            tags = {x.attrib["k"]: x.attrib["v"] for x in elem.findall("tag")}
            refs = [int(x.attrib["ref"]) for x in elem.findall("nd")]
            reasons = {}
            for d in ("forward", "backward"):
                ledger.take("transition_checks")
                why = compiler.way_access(w, tags, d)[4]
                reasons[d] = sorted(x for x in why if x.split(":")[0] in KINDS)
            out[w] = {"version": elem.attrib.get("version"), "refs": refs,
                      "tags": tags, "routable": OG.graph_class(tags) is not None,
                      "reasons": reasons}
        root.remove(elem)
        elem.clear()
    return out
