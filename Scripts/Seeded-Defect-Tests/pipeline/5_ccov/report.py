"""Round 5 (CCov): write results/5_ccov/CCov2_Baseline_vs_Mutants_Round5.xlsx.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json, sys
import numpy as np
from collections import Counter
import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter
import mut5
R = json.load(open(config.out("5_ccov", "ccov2_results.json")))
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
            if v in ("Yes", "NO"):
                row[0].fill = PatternFill("solid", fgColor="C6EFCE" if v == "Yes" else "F8CBAD")
    ws.freeze_panes = "B2"; ws.auto_filter.ref = ws.dimensions
EXP = {"REPLACE_DEC": "Drop", "RESTORE_COND": "Incomplete drops; restored = baseline", "EQUIV_COND": "Unchanged", "ADD_UNRELATED_DEC": "Unchanged",
       "DUPLICATE_COND": "Unchanged", "NEGATE": "Loses its match (drops unless another node covers it)", "THRESHOLD_BOOL": "Loses its match (drops unless another node covers it)"}
rows = R["rows"]; init = R["init"]
summ = []
for k in mut5.TYPES:
    s = [x for x in rows if x["kind"] == k]; sd = [x for x in s if x["defined"]]
    obs = [((x["ci"] if k == "RESTORE_COND" else x["cm"]) - x["cb"]) for x in sd]
    ed = [x for x in sd if k == "RESTORE_COND" or (x["req_delta"] is not None and x["req_delta"] < 0)]
    reg = sum(1 for x in ed if ((x["ci"] if k == "RESTORE_COND" else x["cm"]) - x["cb"]) < -1e-12)
    summ.append([mut5.NAMES[k], len(s), len(sd), EXP[k], len(ed), reg, sum(abs(o) < 1e-12 for o in obs), sum(o < -1e-12 for o in obs), sum(o > 1e-12 for o in obs),
                 sum(bool(x["agree"]) for x in sd), sum(x["script_ok"] for x in s),
                 sum(1 for x in sd if abs(x["cm"] - x["cb"]) < 1e-12) if k == "RESTORE_COND" else ""])
summ.append(["All", len(rows), sum(s[2] for s in summ), "", sum(s[4] for s in summ), sum(s[5] for s in summ), sum(s[6] for s in summ), sum(s[7] for s in summ),
             sum(s[8] for s in summ), sum(s[9] for s in summ), sum(s[10] for s in summ), ""])
cat = Counter()
for x in rows:
    if x["defined"] and x["kind"] in ("REPLACE_DEC", "RESTORE_COND", "NEGATE", "THRESHOLD_BOOL"):
        w = x["why"]
        cat["loss registered" if w.startswith("The edited decision was") else "another node carries the condition at L2 (often an action used as event evidence)" if w.startswith("Another") else
            "no L2 in the baseline" if w.startswith("No L2") else "altered label still matches (negation / conjunct not penalised)"] += 1
both = [x for x in init if x["ccov"] is not None and x["reviewed"] is not None]
f = lambda v: None if v is None else round(v, 4)
readme = [
 ["What was run", "The uploaded ccov_analysis.py (CCOV-2.0), unmodified, with the uploaded RAC-2.0 module and GED-2.0 parser (spaCy en_core_web_sm, NLTK WordNet): load_modules(), the self-test (passed), story_conditions(), evidence_units() and score_condition() with τ = 0.5. CCov = share of the story's conditions reaching level L2 (control-flow representation); levels L0–L3 are reported. The statistics, chance baseline and annotation sheets need the full multi-temperature input and were not produced."],
 ["Script's CCov", "Conditions: conditional clauses (if/when/unless/once/until), temporal phrases (before/after/upon/during/until) and quantities in the 'I want' clause, each linked to its behaviour. Evidence: decisions (label + guards) and actions. L1 = predicate words matched (≥ 0.5); L2 = a matching decision with an alternative path — or, for when/whenever/once, a matching node that precedes the behaviour (event trigger); temporal conditions need the behaviour and event on a common path; L3 = the behaviour is branch-specific (or correctly ordered). Polarity is left to human coders by design."],
 ["Two expectations tested", "(1) Requirement level: the round-5 expected response (agreement = same direction on CCov; restore: the incomplete version must drop). (2) Script level: predicted by blanking the edited decision's label in the script's parsed baseline (= 'the altered text no longer matches') and scoring that graph before the mutant; no change predicted for equivalent wording, unrelated and duplicate decisions. A mutant scoring above this prediction shows the script still matching the altered text."],
 ["Initial sample", f"CCov-2.0 is defined for {sum(x['ccov'] is not None for x in init)} diagrams (8 stories: S012, S018, S025, S029, S044, S057, S067, S105). It equals the reviewed condition coverage in {sum(abs(x['ccov'] - x['reviewed']) < 1e-9 for x in both)} of {len(both)} (the earlier CCov script: 29 of 35). The two differences: S025-DSK and S057-GEM reach only L1."],
 ["Label-editing changes on defined stories (26)", "; ".join(f"{k}: {v}" for k, v in cat.items()) + "."],
]
sheet("README", ["Item", "Detail"], readme, [24, 140], first=True)
sheet("Summary", ["Change", "Mutants", "CCov defined", "Expected response (round 5)", "Defined mutants where a drop was expected", "Drops registered", "Observed: unchanged",
                  "Observed: lower", "Observed: higher", "Agrees with round-5 expectation (defined)", "Script-level prediction met", "Restored = baseline"],
      summ, [55, 8, 8, 30, 11, 9, 9, 9, 9, 11, 11, 9])
comp = []
for x in rows:
    if not x["defined"]:
        comp.append([x["mid"], x["base"], x["change"], x["target"], x["condtext"], "none (no recognised condition)", "", None, None, None, None, "Yes", "n/a", x["why"], "", ""])
        continue
    comp.append([x["mid"], x["base"], x["change"], x["target"], x["condtext"], x["conds"], x["old"] or "—", f(x["cb"]),
                 (f"incomplete {x['ci']:.1f}, restored {x['cm']:.1f}" if x["kind"] == "RESTORE_COND" else f(x["cm"])), f"L{x['lb']} → " + (f"L{x['li']} → L{x['lm']}" if x["kind"] == "RESTORE_COND" else f"L{x['lm']}"),
                 f(x["pred"]), "Yes" if x["script_ok"] else "NO", "Yes" if x["agree"] else "NO", x["why"], x["ev_b"], x["ev_i"] or x["ev_m"]])
sheet("Comparison", ["Mutant", "Baseline", "Change", "Target condition", "Reviewed condition text", "Script conditions", "Edited decision (baseline)", "CCov baseline",
                     "CCov mutant", "Level", "Script-level prediction", "Script-level prediction met", "Agrees with round-5 expectation", "Explanation",
                     "Baseline evidence", "Mutant (or incomplete) evidence"], comp, [15, 13, 28, 8, 26, 28, 26, 8, 14, 12, 9, 9, 9, 50, 44, 44], flag=(12, 13))
sheet("Initial sample", ["Diagram", "Script conditions", "CCov", "Level", "Evidence", "Reviewed condition coverage", "Equal"],
      [[x["id"], x["conds"] or "none", f(x["ccov"]), None if x["level"] is None else f"L{x['level']}", x["ev"], f(x["reviewed"]),
        ("Yes" if abs(x["ccov"] - x["reviewed"]) < 1e-9 else "No") if (x["ccov"] is not None and x["reviewed"] is not None) else "n/a"] for x in init],
      [13, 36, 8, 7, 60, 10, 7])
wb.save(config.out("5_ccov", "CCov2_Baseline_vs_Mutants_Round5.xlsx"))
for s in summ: print(s)
print(cat)
