"""Round 1 (DMC): write results/1_dmc/DMC_Baseline_vs_Mutants.xlsx from dmc_results.json.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json
from collections import Counter
import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter
R = json.load(open(config.out("1_dmc", "dmc_results.json")))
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
            row[0].fill = PatternFill("solid", fgColor="C6EFCE" if v == "Yes" else ("F8CBAD" if v.startswith("NO") else "FFFFFF"))
    ws.freeze_panes = "B2"; ws.auto_filter.ref = ws.dimensions
c = R["cmp"]
types = ["Add one complete decision–merge structure", "Remove a complete decision–merge structure and reconnect the remaining flow",
         "Add one complete fork–join structure", "Change connections while preserving all control-node counts", "Change only action or condition wording"]
summ = []
for t in types:
    s = [x for x in c if x[2] == t]
    summ.append([t, len(s), sum(x[5] == "Yes" for x in s), sum(x[11] == "Yes" for x in s), sum(x[9] < 1 for x in s),
                 sum(x[12].endswith("→ consistent") for x in s), sum(x[14] == "Yes" for x in s), sum(x[15] == "Yes" for x in s)])
summ.append(["All changes", len(c), sum(x[5] == "Yes" for x in c), sum(x[11] == "Yes" for x in c), sum(x[9] < 1 for x in c),
             sum(x[12].endswith("→ consistent") for x in c), sum(x[14] == "Yes" for x in c), sum(x[15] == "Yes" for x in c)])
readme = [
 ["What was run", "The uploaded dmc_analysis.py (DMC-3.0), unmodified; its self-test passed. Its diagram-level analyser (analyse_diagram), its PlantUML syntax checker (plantuml_check, PlantUML 1.2024.7) and its skeleton_similarity function were applied to the 100 original diagrams of the 20-story sample, the repaired copy S095-GRK-R1, and the 100 mutants."],
 ["Why not the full CLI", "The script's statistical pipeline (run-pair reproducibility, Friedman/Wilcoxon tests, GEE) needs workbooks with two runs per story at three temperatures. The baseline and mutant sets have one diagram per story and model, so those statistics are not defined for them. The baseline-vs-mutant comparison uses the same skeleton-similarity measure the script uses between runs."],
 ["Mapping to expected responses", "Expected Decision Δ ↔ DMC decision_nodes Δ (1 per if/elseif/while/repeat/switch). Expected merge Δ ↔ DMC merge_nodes Δ (closed decision structures). Expected fork Δ ↔ n_fork Δ. Expected join Δ ↔ Δ(closed forks) = Δ(n_fork − n_concurrency_unbalanced). Actions, nodes, edges and Petri-net sizes are not measured by the DMC script."],
 ["Skeleton expectations", "ADD decision–merge: +IF +ELSE +ENDIF. REMOVE: −IF −ENDIF (−ELSE if present). ADD fork–join: skeleton unchanged (forks are not skeleton tokens). Change connections: token counts unchanged (an ELSE may be added if the decision had none); order changes only when the swapped branches differ in structure. Change wording: identical skeleton."],
 ["Also required", "Both baseline and mutant are DMC-consistent (no unclosed/misnested/orphan/branch-order/dead-merge violations) and the mutant is accepted by PlantUML."],
 ["Baseline for S095-GRK", "The original is DMC-inconsistent (orphan 'repeat while' closer) and PlantUML rejects it ('Cannot find repeat'); its mutant was derived from the repaired copy S095-GRK-R1, which is used as the comparison baseline."],
 ["Merge definitions", "The DMC script counts every closed decision structure as a merge, including terminal merges (all branches end in stop) and redundant merges (one live branch). The baseline graph pipeline counts only merges that join two or more continuing flows. Decision counts agree for all 100 parsable originals; merge counts differ in 16 diagrams for exactly this reason (Cross-tool sheet). Deltas are unaffected because the mutations never touch such structures."],
]
sheet("README", ["Item", "Detail"], readme, [24, 140], first=True)
sheet("Summary", ["Change", "Mutants", "Control-node counts as expected", "Skeleton response as expected", "Skeleton similarity < 1 (DMC detects a change)",
                  "Still DMC-consistent", "Mutant renders", "All expectations met"], summ, [60, 9, 14, 14, 16, 12, 10, 12])
sheet("Comparison", ["Mutant", "Baseline", "Change", "Expected structural response", "Observed by DMC script", "Counts match",
                     "Expected skeleton response", "Baseline skeleton", "Mutant skeleton", "Skeleton similarity", "Token changes", "Skeleton as expected",
                     "DMC consistency (baseline → mutant)", "Baseline renders", "Mutant renders", "All expectations met"],
      c, [14, 12, 30, 34, 44, 9, 40, 40, 40, 10, 18, 10, 22, 9, 9, 10], flag=(6, 12, 16))
K = ["parse_ok", "dmc_consistent", "dmc_score", "n_structures", "n_if", "n_while", "n_repeat", "n_elif", "n_else", "decision_nodes", "merge_nodes",
     "n_well_formed", "n_fork", "joins", "n_merge_redundant", "n_merge_terminal", "n_unclosed", "n_misnested", "n_orphan_closer", "n_orphan_branch",
     "n_branch_order", "n_dead_merge", "skeleton", "renders_ok", "plantuml_message", "warnings", "errors"]
sheet("DMC initial sample", ["Diagram", "Story #", "Model"] + K, [[r["id"], r["story"], r["model"]] + [r[k] for k in K] for r in R["init"]],
      [13, 7, 9] + [8] * 22 + [40, 8, 24, 30, 20])
sheet("DMC mutants", ["Mutant", "Baseline", "Change"] + K, [[r["id"], r["baseline"], r["change"]] + [r[k] for k in K] for r in R["mut"]],
      [14, 12, 28] + [8] * 22 + [40, 8, 24, 30, 20])
sheet("Cross-tool baseline", ["Diagram", "DMC decision nodes", "Graph decisions", "DMC merge nodes", "Graph merges", "DMC forks", "Graph forks",
                              "DMC joins", "Graph joins", "Decision counts agree", "Note"], R["x"], [13, 10, 10, 10, 10, 8, 8, 8, 8, 10, 70], flag=(10,))
wb.save(config.out("1_dmc", "DMC_Baseline_vs_Mutants.xlsx")); print("saved")
