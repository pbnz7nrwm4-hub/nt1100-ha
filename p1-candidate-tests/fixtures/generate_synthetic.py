"""Deterministic NTR1 fixtures. Invented geometry in the Pacific, not real travel data.
Run from any directory. No input from previous fixtures, GPS logs or maps.
"""
import json, struct, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent.parent / 'nt1100_jazdy'))
from route_integrity import HEADER, POINT, inspect_ntr

def make(n, variant, rid, rev, distance, ticks, counts, wps, lat, lon):
    nt, nl, nc, nw = counts
    out = bytearray(HEADER.pack(b'NTR1', 1, variant, len(wps), rid, rev, n, nt, nl, nc, nw, 0, b'Synthetic NTR1'))
    for i in range(n):
        # Independent mathematical path; deliberately not an actual road.
        out += POINT.pack(lat + i * 120, lon + i * 40 + (i*i)//n, distance*i//(n-1), ticks*i//(n-1))
    def positions(count):
        return [(i+1)*(n-1)//(count+1) for i in range(count)]
    for i in positions(nt): out += struct.pack('<IBBH32s', i, 1, 0, 0, b'Synthetic turn')
    for i in positions(nl): out += struct.pack('<IBBH', i, 50, 0, 0)
    for i in positions(nc): out += struct.pack('<IBBH', i, 1, 50, 0)
    for i in positions(nw): out += struct.pack('<IIbBBB', i, 1700000000, 15, 10, 0, 5)
    for i,k,leg in wps: out += struct.pack('<IBBH32s', i,k,leg,0,b'Synthetic point')
    return bytes(out)

vectors = []
for name, blob in [
    ('demo.ntr',make(1023,0,0,1,21918,148,(8,6,3,5),[(509,1,0),(1022,2,0)],-40000000,-140000000)),
    ('trasa.ntr',make(101,5,5,777,1997,11,(2,2,1,1),[(26,1,3),(100,2,1)],-41000000,-141000000)),
]:
    (ROOT/name).write_bytes(blob)
    vectors.append(dict(inspect_ntr(blob),file=name))
(ROOT/'vectors.json').write_text(json.dumps({'encoding':'lat/lon int32 little-endian; full point record <iiIH','schema':1,'provenance':'synthetic, generated without real travel data','vectors':vectors},indent=2,sort_keys=True)+'\n')
