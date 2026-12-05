#!/usr/bin/env python3
"""Quad-mesh quality metrics + comparison against a baseline result.

Metrics (numpy only, no scipy):
  - face/vertex counts
  - irregular vertices: valence != 4 (count and fraction)
  - per-quad minimum interior angle (deg): mean, 5th percentile, worst
  - per-quad aspect ratio (longest edge / shortest edge): mean, worst
  - directed Hausdorff (approximate): area-weighted random surface samples,
    min distance to the other mesh's triangles (exact point-triangle distance:
    best of plane-projection-if-inside / 3 edge segments / 3 vertices),
    normalized by the reference bounding-box diagonal
  - manifoldness: every undirected edge used exactly twice, no duplicate
    directed edges

Usage:
    python3 scripts/quality.py --ref INPUT.obj --out RESULT.obj \
        [--baseline BASELINE_RESULT.obj] [--json out.json] [--samples 4096]
"""
import argparse
import json

import numpy as np


def load_obj(path):
    verts, faces = [], []
    with open(path) as f:
        for line in f:
            if line.startswith("v "):
                verts.append([float(x) for x in line.split()[1:4]])
            elif line.startswith("f "):
                idx = []
                for tok in line.split()[1:]:
                    i = int(tok.split("/")[0])
                    idx.append(i - 1 if i > 0 else len(verts) + i)
                faces.append(idx)
    return np.array(verts, dtype=np.float64), faces


def edge_stats(faces):
    valence = {}
    directed = {}
    for f in faces:
        n = len(f)
        for i in range(n):
            a, b = f[i], f[(i + 1) % n]
            valence[a] = valence.get(a, 0) + 1
            directed[(a, b)] = directed.get((a, b), 0) + 1
    manifold = all(c == 1 and directed.get((b, a), 0) == 1 for (a, b), c in directed.items())
    return valence, manifold


def quad_stats(faces, verts):
    """Min interior angle (deg) and aspect ratio per quad."""
    min_angles, aspects = [], []
    for f in faces:
        if len(f) != 4:
            continue
        p = np.array([verts[i] for i in f])
        angles = []
        for i in range(4):
            v1 = p[(i - 1) % 4] - p[i]
            v2 = p[(i + 1) % 4] - p[i]
            n1, n2 = np.linalg.norm(v1), np.linalg.norm(v2)
            if n1 < 1e-12 or n2 < 1e-12:
                angles.append(0.0)
            else:
                angles.append(np.degrees(np.arccos(np.clip(np.dot(v1, v2) / (n1 * n2), -1, 1))))
        min_angles.append(min(angles))
        edges = np.linalg.norm(np.roll(p, -1, axis=0) - p, axis=1)
        emin = edges.min()
        aspects.append(edges.max() / emin if emin > 1e-12 else np.inf)
    return np.array(min_angles), np.array(aspects)


def sample_points(verts, faces, n_samples, rng):
    """Area-weighted random surface points over the triangle faces."""
    tri = np.array([[verts[i] for i in f] for f in faces if len(f) == 3])
    if len(tri) == 0:
        return verts[rng.integers(0, len(verts), n_samples)]
    area = 0.5 * np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
    cum = np.cumsum(area)
    idx = np.clip(np.searchsorted(cum, rng.random(n_samples) * cum[-1]), 0, len(tri) - 1)
    su = np.sqrt(rng.random(n_samples))
    r2 = rng.random(n_samples)
    w0 = 1.0 - su
    w1 = su * (1.0 - r2)
    w2 = su * r2
    t = tri[idx]
    return t[:, 0] * w0[:, None] + t[:, 1] * w1[:, None] + t[:, 2] * w2[:, None]


def _seg_dist(p, a, b):
    """Distance from point p to segment a-b (p: (3,), a,b: (N,3))."""
    ab = b - a
    denom = np.einsum("ij,ij->i", ab, ab)
    t = np.clip(np.einsum("ij,ij->i", p - a, ab) / np.where(denom > 1e-24, denom, 1.0), 0.0, 1.0)
    q = a + t[:, None] * ab
    return np.linalg.norm(p - q, axis=1)


def point_tri_dist(p, tri):
    """Exact min distance from point p (3,) to each triangle in tri (N,3).

    Candidate set (complete): perpendicular plane projection when its
    barycentric coords are inside the triangle, closest point on each of the
    3 edges, and the 3 vertices.
    """
    a, b, c = tri[:, 0], tri[:, 1], tri[:, 2]
    v0, v1, v2 = b - a, c - a, p - a
    d00 = np.einsum("ij,ij->i", v0, v0)
    d01 = np.einsum("ij,ij->i", v0, v1)
    d11 = np.einsum("ij,ij->i", v1, v1)
    d20 = np.einsum("ij,ij->i", v2, v0)
    d21 = np.einsum("ij,ij->i", v2, v1)
    det = d00 * d11 - d01 * d01
    best = np.minimum(np.linalg.norm(p - a, axis=1),
                      np.minimum(np.linalg.norm(p - b, axis=1), np.linalg.norm(p - c, axis=1)))
    ok = np.abs(det) > 1e-24
    if ok.any():
        u = (d11 * d20 - d01 * d21) / np.where(ok, det, 1.0)
        w = (d00 * d21 - d01 * d20) / np.where(ok, det, 1.0)
        inside = ok & (u >= 0) & (w >= 0) & (u + w <= 1)
        if inside.any():
            proj = a + u[:, None] * v0 + w[:, None] * v1
            d_plane = np.linalg.norm(p - proj, axis=1)
            best = np.where(inside, np.minimum(best, d_plane), best)
    best = np.minimum(best, _seg_dist(p, a, b))
    best = np.minimum(best, _seg_dist(p, b, c))
    best = np.minimum(best, _seg_dist(p, c, a))
    return best


def directed_hausdorff(a_verts, a_faces, b_verts, b_faces, n_samples, rng):
    """max over sampled points on A of dist(point, B), / bbox diagonal of A."""
    scale = np.linalg.norm(a_verts.max(axis=0) - a_verts.min(axis=0))
    pa = sample_points(a_verts, a_faces, n_samples, rng)
    tri_b = []
    for f in b_faces:
        if len(f) == 3:
            tri_b.append([b_verts[i] for i in f])
        elif len(f) == 4:
            p0, p1, p2, p3 = (b_verts[i] for i in f)
            tri_b.append([p0, p1, p2])
            tri_b.append([p0, p2, p3])
    tri_b = np.array(tri_b) if tri_b else np.empty((0, 3, 3))
    if len(tri_b) == 0:
        return float("nan")
    dmax = 0.0
    for s in range(0, len(pa), 64):
        chunk = pa[s:s + 64]
        best = np.full(len(chunk), np.inf)
        for s2 in range(0, len(tri_b), 8192):
            dd = np.stack([point_tri_dist(p, tri_b[s2:s2 + 8192]) for p in chunk], axis=0)
            best = np.minimum(best, dd.min(axis=1))
        dmax = max(dmax, float(best.max()))
    return dmax / scale


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--baseline", default=None)
    ap.add_argument("--json", default=None)
    ap.add_argument("--samples", type=int, default=4096)
    args = ap.parse_args()

    ref_v, ref_f = load_obj(args.ref)
    out_v, out_f = load_obj(args.out)

    valence, manifold = edge_stats(out_f)
    irregular = sum(1 for v in valence.values() if v != 4)
    min_ang, aspect = quad_stats(out_f, out_v)

    rng = np.random.default_rng(42)
    h_ab = directed_hausdorff(ref_v, ref_f, out_v, out_f, args.samples, rng)
    h_ba = directed_hausdorff(out_v, out_f, ref_v, ref_f, args.samples, rng)

    res = {
        "faces": len(out_f),
        "verts": len(out_v),
        "irregular_verts": irregular,
        "irregular_frac": irregular / max(1, len(out_v)),
        "min_angle_mean_deg": float(min_ang.mean()) if len(min_ang) else None,
        "min_angle_p5_deg": float(np.percentile(min_ang, 5)) if len(min_ang) else None,
        "min_angle_worst_deg": float(min_ang.min()) if len(min_ang) else None,
        "aspect_mean": float(np.mean(aspect[np.isfinite(aspect)])) if len(aspect) else None,
        "aspect_worst": float(np.max(aspect[np.isfinite(aspect)])) if len(aspect) else None,
        "hausdorff_ref_to_out": h_ab,
        "hausdorff_out_to_ref": h_ba,
        "hausdorff_sym": max(h_ab, h_ba),
        "manifold": manifold,
    }
    print(json.dumps(res, indent=2))

    if args.baseline:
        bv, bf = load_obj(args.baseline)
        bval, bman = edge_stats(bf)
        bi = sum(1 for v in bval.values() if v != 4)
        bang, baspect = quad_stats(bf, bv)
        rng2 = np.random.default_rng(42)
        baseline = {
            "faces": len(bf),
            "verts": len(bv),
            "irregular_verts": bi,
            "min_angle_mean_deg": float(bang.mean()),
            "min_angle_p5_deg": float(np.percentile(bang, 5)),
            "min_angle_worst_deg": float(bang.min()),
            "aspect_mean": float(np.mean(baspect[np.isfinite(baspect)])),
            "aspect_worst": float(np.max(baspect[np.isfinite(baspect)])),
            "hausdorff_ref_to_out": directed_hausdorff(ref_v, ref_f, bv, bf, args.samples, rng2),
            "hausdorff_out_to_ref": directed_hausdorff(bv, bf, ref_v, ref_f, args.samples, rng2),
            "manifold": bman,
        }
        baseline["hausdorff_sym"] = max(baseline["hausdorff_ref_to_out"], baseline["hausdorff_out_to_ref"])

        def pct(new, old):
            return (new - old) / old * 100.0 if old else float("nan")

        delta = {
            "faces_pct": pct(res["faces"], baseline["faces"]),
            "irregular_verts_pct": pct(res["irregular_verts"], baseline["irregular_verts"]),
            "min_angle_mean_pct": pct(res["min_angle_mean_deg"], baseline["min_angle_mean_deg"]),
            "min_angle_p5_pct": pct(res["min_angle_p5_deg"], baseline["min_angle_p5_deg"]),
            "aspect_mean_pct": pct(res["aspect_mean"], baseline["aspect_mean"]),
            "hausdorff_sym_pct": pct(res["hausdorff_sym"], baseline["hausdorff_sym"]),
        }
        print("\nDelta vs baseline (%):")
        print(json.dumps(delta, indent=2))
        if args.json:
            with open(args.json, "w") as f:
                json.dump({"result": res, "baseline": baseline, "delta_pct": delta}, f, indent=2)
    elif args.json:
        with open(args.json, "w") as f:
            json.dump(res, f, indent=2)


if __name__ == "__main__":
    main()