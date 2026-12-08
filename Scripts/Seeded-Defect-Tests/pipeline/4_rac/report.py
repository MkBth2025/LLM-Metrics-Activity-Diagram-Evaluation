"""Round 4 (RAC): write results/4_rac/RAC2_Baseline_vs_Mutants_Round4.xlsx.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json, sys
import numpy as np
from collections import Counter
import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter
import mut4
R = json.load(open(config.out("4_rac", "rac2_results.json")))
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
EXP = {"REPLACE_ONLY": "RAC drops by one required action", "RESTORE": "Incomplete version one lower; restored = baseline", "EQUIV": "RAC unchanged",
       "ADD_UNRELATED": "RAC unchanged", "DUPLICATE": "RAC unchanged", "VERB_OBJECT": "Drops if no other action covers the requirement, otherwise unchanged"}
rows = R["rows"]; init = R["init"]
summ = []
for k in mut4.TYPES:
    s = [x for x in rows if x["kind"] == k]
    obs = [((x["vi"] if k == "RESTORE" else x["vm"]) - x["vb"]) for x in s]
    ed = [x for x in s if k == "RESTORE" or x["req_delta"] < 0]
    reg = sum(1 for x in ed if ((x["vi"] if k == "RESTORE" else x["vm"]) - x["vb"]) < -1e-12)
    summ.append([mut4.NAMES[k], len(s), EXP[k], len(ed), reg, sum(abs(o) < 1e-12 for o in obs), sum(o < -1e-12 for o in obs), sum(o > 1e-12 for o in obs),
                 sum(x["agree"] for x in s), sum(x["script_ok"] for x in s),
                 sum(1 for x in s if abs(x["vm"] - x["vb"]) < 1e-12) if k == "RESTORE" else ""])
summ.append(["All", len(rows), "", sum(s[3] for s in summ), sum(s[4] for s in summ), sum(s[5] for s in summ), sum(s[6] for s in summ), sum(s[7] for s in summ),
             sum(s[8] for s in summ), sum(s[9] for s in summ), ""])
cat = Counter()
for x in rows:
    if x["kind"] in ("REPLACE_ONLY", "VERB_OBJECT", "RESTORE"):
        cat["only match lost (drop registered)" if "only match" in x["why"] else ("another candidate also matches" if "another candidate" in x["why"] else "edited action matched no goal requirement")] += 1
iv = [x for x in init if x["reviewed"] is not None]
readme = [
 ["What was run", "The uploaded rac_analysis.py (RAC-2.0), unmodified: load_resources() with the uploaded GED-2.0 script, spaCy en_core_web_sm 3.8.0 and NLTK WordNet; the self-test (passed); and story_requirements(), candidates(), score(), best_match() and coverage() with the default threshold τ = 0.5. RAC uses the goal requirements only, as in the script. The statistics, chance baseline and validation sheets need the full multi-temperature input and were not produced."],
 ["Script's RAC", "Requirements = (verb, object) pairs from the 'I want …' clause (dependency parse). Candidates = action labels and decision conditions. Score = verb evidence (same lemma 1.0, WordNet synonym, derivation, or the user/system perspective table) × weighted object coverage (head noun, modifiers; WordNet noun synonyms 0.8); negation mismatches block a match. Covered when the best candidate scores ≥ 0.5."],
 ["Two expectations tested", "(1) Requirement level: the round-4 expected response (agreement = same direction; restore: the incomplete version must drop). (2) Script level: derived from the script's own baseline matches before scoring — the edited action's matches are removed for replacements, verb–object changes and the incomplete version (new unrelated text assumed to match nothing); no change for equivalents, unrelated additions and duplicates."],
 ["Initial sample", f"RAC-2.0 mean {np.mean([x['rac'] for x in iv]):.3f} vs reviewed requirement-level RAC {np.mean([x['reviewed'] for x in iv]):.3f}; equal in {sum(abs(x['rac'] - x['reviewed']) < 1e-9 for x in iv)} of {len(iv)} originals (the earlier RAC script: 0.547 and 42 of 100)."],
 ["Removal-type changes (50)", "; ".join(f"{k}: {v}" for k, v in cat.items()) + ". Where the script registers no drop, the edited action either was not a match for any goal requirement in the script's inventory, or other candidates (other actions or decision conditions) also match the requirement."],
]
sheet("README", ["Item", "Detail"], readme, [24, 140], first=True)
sheet("Summary", ["Change", "Mutants", "Expected response (round 4)", "Mutants where a drop was expected", "Drops registered", "Observed: unchanged", "Observed: lower",
                  "Observed: higher", "Agrees with round-4 expectation", "Script-level expectation met", "Restored = baseline"], summ, [55, 8, 34, 10, 9, 9, 9, 9, 11, 11, 9])
f = lambda v: None if v is None else round(v, 4)
comp = [[x["mid"], x["base"], x["change"], x["target"], x["reqtext"], "; ".join(x["reqs"]), x["matches"], f(x["vb"]),
         (f"incomplete {x['vi']:.3f}, restored {x['vm']:.3f}" if x["kind"] == "RESTORE" else f(x["vm"])),
         (f"incomplete {x['exp_inc']:.3f}, restored {x['exp_m']:.3f}" if x["kind"] == "RESTORE" else f(x["exp_m"])),
         "Yes" if x["script_ok"] else "NO", "Yes" if x["agree"] else "NO", x["why"], x["eq_info"]] for x in rows]
sheet("Comparison", ["Mutant", "Baseline", "Change", "Round-4 target requirement", "Requirement text", "Script goal requirements", "Baseline matches (score ≥ 0.5)",
                     "RAC baseline", "RAC mutant", "Script-level expected", "Script-level expectation met", "Agrees with round-4 expectation", "Explanation",
                     "Equivalent wording: scores"], comp, [15, 13, 28, 8, 30, 30, 56, 9, 16, 16, 9, 9, 50, 40], flag=(11, 12))
sheet("Initial sample", ["Diagram", "Goal requirements", "Matches", "RAC-2.0", "Reviewed RAC", "Equal"],
      [[x["id"], "; ".join(x["reqs"]), x["matches"], f(x["rac"]), f(x["reviewed"]), "Yes" if x["reviewed"] is not None and abs(x["rac"] - x["reviewed"]) < 1e-9 else "No"] for x in init],
      [13, 34, 70, 9, 9, 7], flag=(6,))
wb.save(config.out("4_rac", "RAC2_Baseline_vs_Mutants_Round4.xlsx"))
for s in summ: print(s)
print(cat)
