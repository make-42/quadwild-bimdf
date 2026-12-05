#!/usr/bin/env python3
"""Check OBJ triangle mesh: counts, manifoldness, watertightness, degenerates, orientation."""
import sys
from collections import defaultdict

def load(path):
    vs, fs = [], []
    with open(path) as f:
        for line in f:
            if line.startswith('v '):
                vs.append(tuple(map(float, line.split()[1:4])))
            elif line.startswith('f '):
                idx = [int(t.split('/')[0]) for t in line.split()[1:]]
                fs.append(tuple(i-1 for i in idx))
    return vs, fs

def main(path):
    vs, fs = load(path)
    n, m = len(vs), len(fs)
    print(f"{path}: {n} vertices, {m} faces")
    bad = [f for f in fs if len(f) != 3]
    print(f"non-triangles: {len(bad)}")
    # degenerate faces (repeated index)
    deg = [f for f in fs if len(set(f)) != 3]
    print(f"degenerate (repeated vertex) faces: {len(deg)}")
    # edge map: directed and undirected
    directed = defaultdict(int)
    undirected = defaultdict(int)
    for a, b, c in fs:
        for u, v in ((a,b),(b,c),(c,a)):
            directed[(u,v)] += 1
            undirected[tuple(sorted((u,v)))] += 1
    nonman = [e for e, c in undirected.items() if c > 2]
    boundary = [e for e, c in undirected.items() if c == 1]
    # orientation consistency: for each undirected edge with 2 uses, directions must oppose
    bad_orient = 0
    for (u, v), c in directed.items():
        if c > 1:
            bad_orient += c - 1
            print(f"  duplicate directed edge ({u},{v}) x{c}")
    print(f"non-manifold edges (>2 faces): {len(nonman)}")
    print(f"boundary edges (holes): {len(boundary)}")
    print(f"orientation conflicts: {bad_orient}")
    # isolated vertices
    used = set()
    for f in fs: used.update(f)
    print(f"vertices unused by any face: {n - len(used)}")
    # euler characteristic
    chi = n - len(undirected) + m
    print(f"Euler characteristic V-E+F = {chi} (genus-0 closed surface => 2)")
    ok = not bad and not deg and not nonman and not boundary and bad_orient == 0 and chi == 2
    print("RESULT:", "MANIFOLD, WATERTIGHT, ORIENTED, GENUS-0" if ok else "PROBLEM FOUND")
    return 0 if ok else 1

if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
