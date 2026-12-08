"""Round 3 (TJS): write results/3_tjs/TJS2_Baseline_vs_Mutants_Round3.xlsx.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json, math, sys
import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter
import mut3
R = json.load(open(config.out("3_tjs", "tjs2_results.json")))
M = ("soft_bigram", "exact_bigram", "strict", "soft_trace", "labelfree_trace")
wb = openpyxl.Workbook(); HDR = PatternFill("solid", fgColor="D9E1F2")
def sheet(title, header, rows, widths, flag=(), first=False):
    ws = wb.active if first else wb.create_sheet(title); ws.title = title
    ws.append(header)
    for r in rows: ws.append(r)
    for row in ws.iter_rows():
        for c in row:
            c.font = Font(name="Arial", size=10, bold=(c.row == 1)); c.alignment = Alignment(wrap_text=True, vertical="top")
    for c in ws[1]: c.fill = HDR
    for i, w in enumerate(widths, 1): ws.column_dimensions[get_column_letter(i)].width = w
    for ci in flag:
        for row in ws.iter_rows(min_row=2, min_col=ci, max_col=ci):
            v = str(row[0].value)
            if v in ("Yes", "No", "NO"):
                row[0].fill = PatternFill("solid", fgColor="C6EFCE" if v == "Yes" else "F8CBAD")
    ws.freeze_panes = "B2"; ws.auto_filter.ref = ws.dimensions
f4 = lambda v: None if v is None or (isinstance(v, float) and math.isnan(v)) else round(v, 4)
R3 = {"INS_TRUNK": "TJS 0 (every path changes)", "ADD_NEW": "Original paths kept, new added (TJS = |P| / |P ∪ new|)",
      "REMOVE_UNIQUE": "Unique paths removed (TJS as calculated)", "LABELS": "TJS remains 1", "ADD_DUP": "TJS remains 1"}
NOW = {"INS_TRUNK": "Strict TJS 0 (every labelled trace changes); bigram TJS stays high (only the bigrams around the insertion change); label-free soft trace < 1 (every trace one action longer).",
       "ADD_NEW": "All measures < 1 (new traces added); label-free soft trace < 1 unless the new branch's activity sequence already occurs (gateways are silent, so the nested decision is invisible).",
       "REMOVE_UNIQUE": "All measures < 1 (traces of the removed branch disappear).",
       "LABELS": "Label-free soft trace remains 1; label-aware measures drop (the relabelled action shares no content word with the original; decision labels are silent and do not count).",
       "ADD_DUP": "Label-free soft trace remains 1 (the new branch repeats an existing activity pattern); label-aware measures drop because the duplicate's actions have new labels."}
readme = [
 ["What was run", "The uploaded tjs_analysis.py (TJS-2.0), unmodified: load_ged_module() with the uploaded GED-2.0 script, the self-test (passed), and score_pair() / compare_profiles() with the script's defaults (loop bound 2, 300 000 states, 20 000 traces, soft-trace cap 200 traces). The statistics section needs two runs per story at three temperatures and was not executed; each baseline–mutant pair is scored exactly as a run pair."],
 ["TJS-2.0 measures", "Traces are sequences of activity events (labels as stemmed content-word sets) from start to completion; gateways are silent, loops unfold 0–2 times, forks interleave with token semantics. soft bigram (primary) and exact bigram: Jaccard over event bigrams (fuzzy with label similarity / exact); strict: Jaccard over whole traces; soft trace: fuzzy Jaccard over traces with label-weighted edit similarity; label-free soft trace: the same with all activities identical (behavioural structure only)."],
 ["Expected responses tested", "(1) Exact values: the known edit of each round-3 mutant was applied to the script's own parse of the baseline and all five measures computed from that edited graph with the script's functions, before the mutant was scored; observed values must match exactly. (2) The response stated per change for this label-aware measure (Expected sheet). (3) Correspondence with the round-3 expectation, which was stated for node-type paths: it carries over to strict TJS for trunk insertions and to the label-free measure for label changes and duplicate branches."],
 ["Initial sample", f"All 101 diagrams (100 originals + S095-GRK-R1) parse and score; each compared with itself gives 1 on every measure, except S145-DSK, whose 546 traces exceed the 200-trace cap of the soft-trace measures (value not computed, by design). No loop bound had to be lowered."],
]
sheet("README", ["Item", "Detail"], readme, [24, 140], first=True)
sheet("Expected", ["Change", "Round-3 expectation (node-type paths)", "Expected response under TJS-2.0"], [[mut3.NAMES[k], R3[k], NOW[k]] for k in mut3.TYPES], [52, 40, 90])
summ = []
for k in mut3.TYPES:
    s = [r for r in R["rows"] if r["kind"] == k]
    rng = lambda key: f"{min(r['obs'][key] for r in s if not math.isnan(r['obs'][key])):.3f}–{max(r['obs'][key] for r in s if not math.isnan(r['obs'][key])):.3f}"
    summ.append([mut3.NAMES[k], len(s), sum(r["exact"] for r in s), sum(r["qual"] for r in s)] + [rng(m) for m in M])
summ.append(["All", len(R["rows"]), sum(r["exact"] for r in R["rows"]), sum(r["qual"] for r in R["rows"])] + [""] * 5)
sheet("Summary", ["Change", "Mutants", "All five measures exactly as computed from the known edit", "Stated response occurred"] + [f"Observed {m}" for m in M],
      summ, [52, 8, 14, 12] + [13] * 5)
comp = []
for r in R["rows"]:
    row = [r["mid"], r["base"], r["change"], NOW[r["kind"]], r["how"], r["t1"], r["t2e"], r["t2o"]]
    for m in M:
        row += [f4(r["exp"][m]), f4(r["obs"][m])]
    row += [f4(r["r3_tjs"]), "Yes" if r["exact"] else "NO", "Yes" if r["qual"] else "No"]
    comp.append(row)
hdr = ["Mutant", "Baseline", "Change", "Expected response", "Known edit applied to script graph", "Baseline traces", "Expected mutant traces", "Observed mutant traces"]
for m in M:
    hdr += [f"Expected {m}", f"Observed {m}"]
hdr += ["Round-3 node-type TJS", "Exactly as expected", "Stated response occurred"]
sheet("Comparison", hdr, comp, [15, 13, 30, 44, 30, 8, 8, 8] + [8] * 10 + [9, 9, 9], flag=(len(hdr) - 1, len(hdr)))
sheet("Initial sample", ["Diagram", "Traces", "Loop bound used"] + [f"Self-comparison {m}" for m in M],
      [[x["id"], x["n_traces"], x["loop_bound"]] + [f4(x["self"][m]) for m in M] for x in R["init"]], [13, 8, 9] + [11] * 5)
wb.save(config.out("3_tjs", "TJS2_Baseline_vs_Mutants_Round3.xlsx")); print("saved")
for s in summ: print(s)
