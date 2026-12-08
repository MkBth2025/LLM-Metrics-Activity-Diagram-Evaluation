"""Round 2 (GED): write results/2_ged/GED_Baseline_vs_Mutants_Round2.xlsx (needs ged_results.json and rule_rows.json).
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json
from collections import Counter, defaultdict
import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter
R = json.load(open(config.out("2_ged", "ged_results.json"))); RULE = {r[0]: r for r in json.load(open(config.out("2_ged", "rule_rows.json")))}
VAR = ("struct", "full", "full_char")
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
            row[0].fill = PatternFill("solid", fgColor="C6EFCE" if v.startswith("Yes") else ("F8CBAD" if v.startswith("NO") else "FFE699"))
    ws.freeze_panes = "B2"; ws.auto_filter.ref = ws.dimensions
EXP = {
 "IDENT": "Similarities 1 and GED 0 in every variant; identity 'identical'.",
 "RENAME": "Similarities should remain 1: GED 0 in every variant; identity 'identical'.",
 "ACT_LABEL": "Structural GED 0 (similarity 1, 'identical'); label-aware GED equals the label distance of the one replaced action (the known edit), so similarity drops only by that amount.",
 "DEC_LABEL": "Structural GED 0 (similarity 1, 'identical'); label-aware GED equals the label distance of the one replaced decision (the known edit).",
 "INSERT": "Costs reflect the known node and edge changes: known edit = 1 node insertion + 1 edge deletion + 2 edge insertions = 4 in every variant; GED ≤ 4.",
 "REMOVE": "Costs reflect the known node and edge changes: known edit = 1 node deletion + 2 edge deletions + 1 edge insertion = 4 in every variant; GED ≤ 4.",
 "REDIRECT": "Node costs 0; known edit = 1 edge deletion + 1 edge insertion = 2 in every variant; GED ≤ 2; counts unchanged.",
}
def verdict(r, v):
    x = r[v]; d = x["ged"] - x["known"]
    if d > 1e-9:
        return "NO — GED exceeds the known edit cost (search failure)"
    if abs(d) <= 1e-9:
        return "Yes — equals known edit cost" + ("" if x["certified"] else " (upper bound; not certified: MILP not run for this variant)")
    ru = RULE.get(r["mutant"])
    if ru and x["certified"] and v in ("struct", "full"):
        return "Yes — cheaper certified optimum, predicted by the chain-shift rule"
    return "Yes — cheaper than the known edit (upper bound ≤ known; not certified)"
comp, summ = [], defaultdict(Counter)
for r in R["rows"]:
    k = r["kind"]
    ident_ok = True
    if k in ("IDENT", "RENAME"):
        ident_ok = all(r[v]["identity"] == "identical" for v in VAR)
    elif k in ("ACT_LABEL", "DEC_LABEL"):
        ident_ok = r["struct"]["identity"] == "identical" and r["full"]["identity"] == "different"
    else:
        ident_ok = all(r[v]["identity"] == "different" for v in VAR)
    vs = [verdict(r, v) for v in VAR]
    overall = all(s.startswith("Yes") for s in vs) and ident_ok
    row = [r["mutant"], r["baseline"], r["change"], r["route"], EXP[k], f"{r['n'][0]}→{r['n'][1]}", f"{r['m'][0]}→{r['m'][1]}"]
    for v, s in zip(VAR, vs):
        x = r[v]
        row += [round(x["known"], 4), round(x["ged"], 4), round(x["lb"], 4), "Yes" if x["certified"] else "No", x["identity"], round(x["sim"], 4), s]
        summ[(r["change"], v)][s.split(" —")[0] + (" (cheaper)" if "cheaper" in s else "")] += 1
    row += ["Yes" if ident_ok else "NO", "Yes" if overall else "NO"]
    comp.append(row)
order = ["Compare the baseline with an identical copy", "Replace one action label with clearly different text, preserving structure",
         "Replace one decision label, preserving structure", "Insert one action into a sequence, reconnecting the flow",
         "Remove one action and reconnect its predecessor to its successor", "Change a directed connection while preserving nodes and labels",
         "Rename internal node IDs without changing the labelled graph"]
srows = []
for ch in order:
    pr = [c for c in comp if c[2] == ch]
    line = [ch, len(pr)]
    for vi, v in enumerate(VAR):
        col = 7 + vi * 7
        eq = sum(c[col + 6].startswith("Yes — equals") for c in pr); ch_ = sum("cheaper" in c[col + 6] for c in pr)
        no = sum(c[col + 6].startswith("NO") for c in pr); ce = sum(c[col + 3] == "Yes" for c in pr)
        line += [eq, ch_, no, ce]
    line += [sum(c[-2] == "Yes" for c in pr), sum(c[-1] == "Yes" for c in pr)]
    srows.append(line)
tot = ["All", len(comp)] + [sum(s[i] for s in srows) for i in range(2, len(srows[0]))]
srows.append(tot)
readme = [
 ["What was run", "The uploaded ged_analysis.py (GED-2.0), unmodified; its self-test passed. Its PlantUML parser (parse_diagram) and its graph-edit-distance engine (compare: multi-start IPFP upper bounds, BRANCH and label-multiset lower bounds, exact MILP for 'struct' and 'full' with a 10 s limit, VF2 identity check) were applied with the script's default settings (5 restarts, 50 IPFP iterations)."],
 ["Why not the full CLI", "The CLI compares two runs per story at three temperatures and adds chance baselines and statistics. The baseline/mutant sets have one diagram per story and model, so those statistics are not defined; each baseline–mutant pair is scored exactly as the CLI scores a run pair."],
 ["Initial sample", "All 100 originals and the repaired copy S095-GRK-R1 were parsed by the script (including the original S095-GRK: the script implicitly closes the orphan structure, as PlantUML-style recovery). Every diagram compared with itself gives GED 0 in all variants. Node and edge counts agree with the baseline graph pipeline in 96 of 100 parsable diagrams; the 4 differences are loops (while/break) that the baseline pipeline models with an explicit loop-entry merge (Initial sample sheet)."],
 ["Routes", "Route A: the script parses both PlantUML texts and compares them (identical copy, both relabels, insertion, removal, and ID renaming — whose PlantUML text is unchanged because PlantUML has no node IDs). Route B: the script's GED engine compares the exported graphs, used where no PlantUML exists (connection change) and to test ID renaming on genuinely renamed and shuffled graphs."],
 ["Variants", "struct = node types only, edge labels ignored; full = node-label token distance and guard distance; full_char = character distance (MILP not run by default, so its values are upper bounds unless the bounds meet). Similarity = 1 − GED / (n1 + n2 + m1 + m2)."],
 ["Expected response", "For every pair the cost of the KNOWN edit path was computed with the script's own exact_cost, by mapping every unchanged node to itself (from parse order, or by node ID for exported graphs). Expected: GED = known cost when the known edit is optimal, and never above it (GED > known would mean the search missed the known path). Identity: identical for copy and renaming; 'identical' (struct) but 'different' (full) for relabels; 'different' otherwise."],
 ["Cheaper optimal paths", "The script lets a node change type at cost 1. When an insertion or removal sits in the unbranched run of actions directly after the start node or directly before the final node, the whole run can shift by one position (start or stop is substituted by an action, or vice versa), which costs 3 instead of 4. In 'full', this also applies when the edited action is directly next to start/stop (no relabel along the run is needed). This rule was formulated after inspecting the first case, then checked against all 27 insertions and removals: it predicts every struct and full value exactly (Chain-shift rule sheet). Every such value is MILP-certified optimal."],
]
sheet("README", ["Item", "Detail"], readme, [24, 140], first=True)
sheet("Summary", ["Change", "Pairs (incl. both routes)"] + [f"{v}: {h}" for v in VAR for h in ("= known edit", "cheaper (explained)", "above known (failure)", "certified")] + ["Identity as expected", "All expectations met"],
      srows, [52, 9] + [9] * 12 + [10, 10])
hdr = ["Mutant", "Baseline", "Change", "Route", "Expected response", "Nodes", "Edges"]
for v in VAR:
    hdr += [f"{v} known-edit cost", f"{v} GED", f"{v} lower bound", f"{v} certified", f"{v} identity", f"{v} similarity", f"{v} verdict"]
hdr += ["Identity as expected", "All expectations met"]
sheet("Comparison", hdr, comp, [14, 12, 28, 22, 44, 7, 7] + [8, 8, 8, 8, 9, 8, 30] * 3 + [9, 9], flag=(len(hdr),))
ih = ["Diagram", "Parsed", "Error", "Warnings", "Script nodes", "Script edges", "start", "action", "decision", "merge", "loop_entry", "fork", "join", "stop", "terminate",
      "Self-comparison GED (max over variants)", "Baseline-pipeline nodes", "Baseline-pipeline edges", "Counts agree"]
irows = []
for r in R["init"]:
    agree = "n/a (baseline pipeline cannot parse)" if r.get("ours_nodes") is None else ("Yes" if (r.get("nodes"), r.get("edges")) == (r["ours_nodes"], r["ours_edges"]) else "No (loop modelling differs)")
    irows.append([r["id"], "Yes" if r["parse_ok"] else "No", r["error"], r["warnings"], r.get("nodes"), r.get("edges")] +
                 [r.get(f"n_{t}") for t in ("start", "action", "decision", "merge", "loop_entry", "fork", "join", "stop", "terminate")] +
                 [r.get("self_ged"), r.get("ours_nodes"), r.get("ours_edges"), agree])
sheet("Initial sample", ih, irows, [13, 7, 12, 30, 8, 8] + [7] * 9 + [12, 10, 10, 18])
rr = [[m, k, "Yes" if pre else "No", "Yes" if suf else "No", "Yes" if a else "No", "Yes" if b else "No", ps, os_, pf, of, "Yes" if (ps == os_ and pf == of) else "NO"]
      for m, k, pre, suf, a, b, ps, os_, pf, of in RULE.values()]
sheet("Chain-shift rule", ["Mutant", "Change", "Edited action in start-side run", "Edited action in stop-side run", "Directly after start", "Directly before stop",
                           "Predicted struct GED", "Observed struct GED", "Predicted full GED", "Observed full GED", "Rule matches"], rr, [14, 10, 12, 12, 10, 10, 10, 10, 10, 10, 9], flag=(11,))
wb.save(config.out("2_ged", "GED_Baseline_vs_Mutants_Round2.xlsx"))
for s in srows: print(s)
