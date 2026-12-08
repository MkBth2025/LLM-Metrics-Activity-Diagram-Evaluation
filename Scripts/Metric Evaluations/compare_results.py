#!/usr/bin/env python3
"""Compare regenerated metric results with the published ones.

Every CSV file in the reference folder is compared with the file of the same
name in the new folder. Numbers must agree within a tolerance; text must match
exactly. Run metadata, reports and figures are not compared, because they
contain file paths, dates and timings.

Usage:
    python compare_results.py NEW_RESULTS_DIR [REFERENCE_DIR] [--rtol 1e-6] [--atol 1e-9]

REFERENCE_DIR defaults to "Results/Metric Evaluations Results" in the repository.
Exit code 0 means every compared file matched.
"""

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
DEFAULT_REFERENCE = REPO / "Results" / "Metric Evaluations Results"

# Columns that identify a row. Rows are matched on these before comparing, because
# parallel runs (GED) write rows in the order they finish.
KEY_COLUMNS = ["model", "source", "metric", "variant", "temperature", "story_id", "story", "run",
               "story_a", "story_b", "run_a", "run_b", "a", "b", "term", "family", "context", "comparison", "test"]

# Columns that measure run time or depend on the machine, not on the analysis.
VOLATILE_COLUMNS = {"seconds", "time", "elapsed", "runtime_s", "wall_seconds"}


def compare_frames(new, ref, rtol, atol):
    """Return a list of human-readable differences (empty if equal)."""
    problems = []
    if list(new.columns) != list(ref.columns):
        missing = [c for c in ref.columns if c not in new.columns]
        extra = [c for c in new.columns if c not in ref.columns]
        problems.append(f"columns differ (missing {missing}, extra {extra})")
    if len(new) != len(ref):
        problems.append(f"{len(new)} rows instead of {len(ref)}")
        return problems
    keys = [c for c in KEY_COLUMNS if c in ref.columns and c in new.columns]
    if keys:
        new = new.sort_values(keys, kind="stable", key=lambda col: col.astype(str)).reset_index(drop=True)
        ref = ref.sort_values(keys, kind="stable", key=lambda col: col.astype(str)).reset_index(drop=True)
    for column in ref.columns:
        if column not in new.columns or column in VOLATILE_COLUMNS or column.startswith("seconds"):
            continue
        a, b = new[column], ref[column]
        a_num = pd.to_numeric(a, errors="coerce").astype(float)
        b_num = pd.to_numeric(b, errors="coerce").astype(float)
        numeric = a_num.notna().eq(a.notna()).all() and b_num.notna().eq(b.notna()).all()
        if numeric and (a.notna().any() or b.notna().any()):
            both_nan = a_num.isna() & b_num.isna()
            close = np.isclose(a_num.fillna(0), b_num.fillna(0), rtol=rtol, atol=atol) & ~(a_num.isna() ^ b_num.isna())
            bad = ~(close | both_nan)
            if bad.any():
                worst = (a_num - b_num).abs()[bad].max()
                problems.append(f"{column}: {int(bad.sum())} value(s) differ (largest difference {worst:.6g})")
        else:
            bad = ~((a.astype(str) == b.astype(str)) | (a.isna() & b.isna()))
            if bad.any():
                i = bad.idxmax()
                problems.append(f"{column}: {int(bad.sum())} value(s) differ, e.g. row {i}: {a[i]!r} vs {b[i]!r}")
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("new", type=Path, help="folder with regenerated results (e.g. results)")
    parser.add_argument("reference", type=Path, nargs="?", default=DEFAULT_REFERENCE,
                        help=f"published results (default: {DEFAULT_REFERENCE})")
    parser.add_argument("--rtol", type=float, default=1e-6, help="relative tolerance for numbers")
    parser.add_argument("--atol", type=float, default=1e-9, help="absolute tolerance for numbers")
    args = parser.parse_args()

    if not args.reference.is_dir():
        sys.exit(f"Reference folder not found: {args.reference}")
    if not args.new.is_dir():
        sys.exit(f"Results folder not found: {args.new}")

    matched = differed = missing = 0
    skipped = set()
    for ref_file in sorted(args.reference.rglob("*.csv")):
        rel = ref_file.relative_to(args.reference)
        new_file = args.new / rel
        if len(rel.parts) > 1 and not (args.new / rel.parts[0]).is_dir():
            skipped.add(rel.parts[0])  # this analysis was not run
            continue
        if not new_file.exists():
            print(f"MISSING  {rel}")
            missing += 1
            continue
        try:
            problems = compare_frames(pd.read_csv(new_file), pd.read_csv(ref_file), args.rtol, args.atol)
        except pd.errors.EmptyDataError:
            problems = [] if new_file.read_bytes().strip() == ref_file.read_bytes().strip() else ["file contents differ"]
        if problems:
            differed += 1
            print(f"DIFFERS  {rel}")
            for p in problems:
                print(f"           {p}")
        else:
            matched += 1
            print(f"ok       {rel}")

    if skipped:
        print(f"\nNot compared (no regenerated folder): {', '.join(sorted(skipped))}")
    print(f"\n{matched} matched, {differed} differ, {missing} missing")
    sys.exit(0 if differed == 0 and missing == 0 else 1)


if __name__ == "__main__":
    main()
