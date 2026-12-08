"""Compare a pipeline run (results/) with the workbooks reported in the paper (reference_results/).

Every sheet and every cell value is compared (numbers with a relative tolerance of 1e-6,
so floating-point noise across platforms is ignored). Exit code 0 = everything identical.

    python tools/compare_results.py [results_dir] [reference_dir]
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "lib"))
import config  # repository paths
import math

import openpyxl

res_dir = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else config.RESULTS
ref_dir = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else config.ROOT / "reference_results"


def same(a, b):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-9)
    return a == b


total_diff = 0
for ref in sorted(ref_dir.glob("*.xlsx")):
    hits = list(res_dir.glob(f"*/{ref.name}"))
    if not hits:
        print(f"MISSING  {ref.name} (not produced; was its round run?)")
        total_diff += 1
        continue
    a, b = openpyxl.load_workbook(ref, read_only=True), openpyxl.load_workbook(hits[0], read_only=True)
    diffs = []
    if a.sheetnames != b.sheetnames:
        diffs.append(f"sheets differ: {a.sheetnames} vs {b.sheetnames}")
    for s in a.sheetnames:
        if s not in b.sheetnames:
            continue
        ra, rb = list(a[s].iter_rows(values_only=True)), list(b[s].iter_rows(values_only=True))
        if len(ra) != len(rb):
            diffs.append(f"{s}: {len(ra)} vs {len(rb)} rows")
        for i, (x, y) in enumerate(zip(ra, rb), 1):
            for j in range(max(len(x), len(y))):
                u = x[j] if j < len(x) else None
                v = y[j] if j < len(y) else None
                if not same(u, v):
                    diffs.append(f"{s}!{openpyxl.utils.get_column_letter(j + 1)}{i}: reference {str(u)[:70]!r} vs run {str(v)[:70]!r}")
    print(f"{'IDENTICAL' if not diffs else 'DIFFERS  '} {ref.name}" + (f"  ({len(diffs)} differences)" if diffs else ""))
    for d in diffs[:8]:
        print("           " + d)
    total_diff += len(diffs)
print("\nAll workbooks identical to the reference." if not total_diff else f"\n{total_diff} differences in total.")
sys.exit(1 if total_diff else 0)
