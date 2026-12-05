#!/usr/bin/env python3
"""Repeat-run benchmark harness for the QuadWild-BiMDF pipeline.

Runs `quadwild <mesh> 3` N times (each in a fresh directory with copies of
the input mesh + basic_setup.txt), parses the `BENCH stage=...` lines the
instrumented binary prints, and reports median + spread per stage.

Usage:
    python3 scripts/bench.py --mesh bench_in/spot.obj [--runs 10]
        [--out-dir bench_out/spot] [--binary build/Build/bin/quadwild]
        [--set KEY=VAL ...] [--quality --baseline-final bench_out/spot/final.obj]

Env vars set via --set are passed to the binary's environment (e.g.
--set QW_FAST=1 --set OMP_NUM_THREADS=4).
"""
import argparse
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BENCH_RE = re.compile(r"BENCH stage=(\S+) wall_ms=([\d.]+)(?: user_ms=([\d.]+))?")


def run_once(binary, mesh_src, run_dir, extra_env):
    mesh = Path(mesh_src)
    shutil.copy2(mesh, run_dir / mesh.name)
    setup = REPO / "bench_in" / "basic_setup.txt"
    if setup.exists():
        shutil.copy2(setup, run_dir / "basic_setup.txt")
    env = dict(os.environ)
    env.update(extra_env)
    cmd = ["nix", "develop", "-c", "bash", "-c",
           "cd '{}' && '{}' '{}' 3 > run.log 2>&1".format(
               run_dir, binary, mesh.name)]
    r = subprocess.run(cmd, cwd=REPO, env=env, capture_output=True, text=True)
    return r.returncode, run_dir / "run.log"


def parse_log(path):
    stages = {}
    with open(path) as f:
        for line in f:
            m = BENCH_RE.match(line.strip())
            if m:
                name, wall = m.group(1), float(m.group(2))
                user = float(m.group(3)) if m.group(3) else None
                stages.setdefault(name, []).append((wall, user))
    return stages


def summarize(all_stages):
    out = {}
    for name, samples in all_stages.items():
        walls = [w for w, _ in samples]
        users = [u for _, u in samples if u is not None]
        entry = {
            "n": len(walls),
            "wall_median_ms": statistics.median(walls),
            "wall_min_ms": min(walls),
            "wall_max_ms": max(walls),
        }
        if len(walls) > 1:
            entry["wall_stdev_ms"] = statistics.stdev(walls)
        if users:
            entry["user_median_ms"] = statistics.median(users)
        out[name] = entry
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mesh", required=True)
    ap.add_argument("--out-dir", default=None)
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--binary", default=str(REPO / "build/Build/bin/quadwild"))
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VAL")
    ap.add_argument("--quality", action="store_true")
    ap.add_argument("--baseline-final", default=None)
    ap.add_argument("--samples", type=int, default=4096)
    args = ap.parse_args()

    mesh = Path(args.mesh).resolve()
    if not mesh.exists():
        sys.exit("mesh not found: %s" % mesh)
    out_dir = Path(args.out_dir) if args.out_dir else REPO / "bench_out" / mesh.stem
    out_dir.mkdir(parents=True, exist_ok=True)
    binary = str(Path(args.binary).resolve())
    extra_env = dict(kv.split("=", 1) for kv in args.set)

    all_stages = {}
    for i in range(args.runs):
        run_dir = out_dir / ("run_%02d" % i)
        run_dir.mkdir(exist_ok=True)
        rc, log = run_once(binary, mesh, run_dir, extra_env)
        if rc != 0:
            sys.exit("run %d failed (rc=%d), see %s" % (i, rc, log))
        stages = parse_log(log)
        for name, samples in stages.items():
            all_stages.setdefault(name, []).extend(samples)
        print("run %d: total wall %.1f ms" % (
            i, stages.get("total", [(float("nan"))])[0][0]), flush=True)

    # keep the last run's final output for quality comparison
    final_src = out_dir / ("run_%02d" % (args.runs - 1)) / (mesh.stem + "_rem_quadrangulation_smooth.obj")
    final_dst = out_dir / "final.obj"
    if final_src.exists():
        shutil.copy2(final_src, final_dst)

    summary = summarize(all_stages)
    result = {
        "mesh": str(mesh),
        "runs": args.runs,
        "binary": binary,
        "env": extra_env,
        "stages": summary,
    }
    with open(out_dir / "bench_results.json", "w") as f:
        json.dump(result, f, indent=2)

    print("\n%-24s %10s %10s %10s %10s" % ("stage", "median", "min", "max", "stdev"))
    for name in sorted(summary, key=lambda n: -summary[n]["wall_median_ms"]):
        e = summary[name]
        print("%-24s %10.1f %10.1f %10.1f %10s" % (
            name, e["wall_median_ms"], e["wall_min_ms"], e["wall_max_ms"],
            "%.1f" % e["wall_stdev_ms"] if "wall_stdev_ms" in e else "-"))
    print("\nwrote %s" % (out_dir / "bench_results.json"))

    if args.quality:
        qcmd = [sys.executable, str(REPO / "scripts/quality.py"),
                "--ref", str(mesh), "--out", str(final_dst),
                "--samples", str(args.samples),
                "--json", str(out_dir / "quality.json")]
        if args.baseline_final:
            qcmd += ["--baseline", args.baseline_final]
        subprocess.run(qcmd, check=False)


if __name__ == "__main__":
    main()