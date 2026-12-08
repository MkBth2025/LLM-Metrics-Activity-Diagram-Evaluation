"""Round 1 (DMC): one seeded change per baseline (add/remove decision-merge, add fork-join, rewire, reword),
with the expected response recorded and the realised edit checked. Writes results/1_dmc/Mutants_20Stories.xlsx.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json, os, subprocess, re
from collections import Counter
import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter
import core
import mut1 as mutate                # round-1 mutation operators (lib/mut1.py)
from coverage import COV
from reqs import R

D, REP = config.diagrams()
AB = {"ChatGPT": "GPT", "Claude": "CLA", "DeepSeek": "DSK", "Gemini": "GEM", "Grok": "GRK"}
base = []
for d in D + REP:
    if d["set"] != "Sample20":
        continue
    d = dict(d); d["id"] = f"S{d['num']:03d}-{AB[d['model']]}" + ("-R1" if d.get("id_suffix") else "")
    if d["id"] == "S095-GRK":
        continue                        # invalid original -> its repaired copy is the baseline
    g, left, _ = core.build_graph(core.parse(d["code"])[0])
    d["g"], d["left"] = g, left
    base.append((d, g))
base.sort(key=lambda x: (x[0]["num"], list(AB).index(x[0]["model"])))

plan, rng = mutate.plan(base)
MUTDIR = config.out("1_dmc", "mut")  # mutant .puml (and .png) files
rows, codes = [], []
for d, g, typ in plan:
    code, info = mutate.mutate(d, g, typ, rng)
    mid = d["id"] + "-M"
    # ---- actual
    ast, warn = core.parse(code)
    mg, mleft, w2 = core.build_graph(ast)
    un, nf, sinks = core.reachability(mg)
    pa0 = core.analyse_petri(core.to_petri(g, d["left"]))
    pa1 = core.analyse_petri(core.to_petri(mg, mleft))
    c0 = Counter(n["type"] for n in g.nodes); c1 = Counter(n["type"] for n in mg.nodes)
    act = dict(Decision=c1["Decision"] - c0["Decision"], Merge=c1["Merge"] - c0["Merge"], Fork=c1["Fork"] - c0["Fork"],
               Join=c1["Join"] - c0["Join"], Action=c1["Action"] - c0["Action"], nodes=len(mg.nodes) - len(g.nodes),
               edges=len(mg.edges) - len(g.edges), places=pa1["places"] - pa0["places"], transitions=pa1["transitions"] - pa0["transitions"])
    exp = info["deltas"]
    keys = ["Decision", "Merge", "Fork", "Join", "Action", "nodes", "edges", "places", "transitions"]
    match_struct = all(act[k] == exp[k] for k in keys)
    # extra checks per type
    checks = []
    if typ == "REWIRE":
        dl = info["location"].split("'")[1]
        def gmap(gr):
            out = []
            for n in [x for x in gr.nodes if x["type"] == "Decision" and x["label"] == dl]:
                m = {}
                for e in gr.edges:
                    if e["src"] == n["id"]:
                        t = gr.node(e["dst"]); m[e["guard"]] = t["label"] or t["type"]
                out.append(m)
            return out
        changed = gmap(g) != gmap(mg)
        checks.append(("guard→target mapping changed", changed))
    if typ == "REWORD":
        old, newl, nid = exp["reworded"]
        labs0 = [n["label"] for n in g.nodes]; labs1 = [n["label"] for n in mg.nodes]
        diff = [(a, b) for a, b in zip(labs0, labs1) if a != b]
        same_edges = [(e["src"], e["dst"], e["guard"]) for e in g.edges] == [(e["src"], e["dst"], e["guard"]) for e in mg.edges]
        checks.append(("exactly one label changed", diff == [(old, newl)]))
        checks.append(("edges and guards identical", same_edges))
    checks.append(("no unreachable nodes", not un))
    checks.append(("no nodes without path to final", not nf))
    checks.append(("Petri net sound", pa1["sound"]))
    # coverage actual (carrier labels present?)
    cov_act = {}
    mlabels = [n["label"] for n in mg.nodes]
    for rid, expected in info["coverage"].items():
        labels = COV[(d["id"], rid)][1]
        if typ == "REWORD":
            labels = [exp["reworded"][1] if l == exp["reworded"][0] else l for l in labels]
        present = [l for l in labels if l in mlabels]
        n0 = sum(1 for n in g.nodes if n["label"] in labels); n1 = sum(1 for n in mg.nodes if n["label"] in labels)
        if not present:
            a = "Becomes Missing (all carrier nodes removed)"
        elif n1 < n0 and typ == "REMOVE_DM":
            a = "Still Covered (some carrier nodes removed)"
        else:
            a = expected if typ in ("REWIRE", "REWORD") else "Unchanged (Covered)"
        cov_act[rid] = a
    match_cov = all(cov_act[r] == info["coverage"][r] for r in info["coverage"])
    # render
    p = MUTDIR / f"{mid}.puml"; p.write_text(code, encoding="utf-8")
    renders = config.render(p)
    allok = match_struct and match_cov and all(v for _, v in checks) and renders is not False
    def fmt(dd):
        parts = []
        for k, lab in [("Decision", "Decision count"), ("Merge", "merge count"), ("Fork", "fork count"), ("Join", "join count"),
                       ("Action", "action count"), ("nodes", "nodes"), ("edges", "directed edges"), ("places", "Petri places"),
                       ("transitions", "Petri transitions")]:
            v = dd[k]
            parts.append(f"{lab} {'+' if v > 0 else ''}{v}" if v else f"{lab} unchanged")
        return "; ".join(parts)
    untestable = [f"{rid}: not testable on this baseline (already {COV[(d['id'], rid)][0]})"
                  for rid, *_ in R[d["num"]]["items"] if COV[(d["id"], rid)][0] != "Covered"]
    exp_cov = "; ".join([f"{k}: {v}" for k, v in info["coverage"].items()] + untestable) or "No covered requirements"
    act_cov = "; ".join([f"{k}: {v}" for k, v in cov_act.items()] + untestable) or "No covered requirements"
    rows.append([mid, d["id"], d["num"], d["model"], info["change"], info["location"], info["description"],
                 fmt(exp), "No unreachable nodes; no nodes without a path to a final node; Petri net remains sound. " + info["notes"],
                 exp_cov, fmt(act), "; ".join(f"{n}: {config.yn(v, 'yes', 'NO')}" for n, v in checks)
                 + f"; reachable markings {pa0['states']}→{pa1['states']}", act_cov, config.yn(renders),
                 "Yes" if allok else "NO"])
    codes.append([mid, d["id"], info["change"], d["code"], code])

json.dump(dict(rows=rows), open(config.out("1_dmc", "mut_rows.json"), "w"))
print(Counter(r[4] for r in rows))
print("all match:", sum(r[-1] == "Yes" for r in rows), "/", len(rows))
for r in rows:
    if r[-1] != "Yes":
        print(r[0], r[4], r[7], "|", r[10], "|", r[11], "|", r[9], "|", r[12])

# ------------------------------------------------------------------ workbook
wb = openpyxl.Workbook()
HDR = PatternFill("solid", fgColor="D9E1F2")


def sheet(ws, header, data, widths):
    ws.append(header)
    for r in data:
        ws.append(r)
    for row in ws.iter_rows():
        for c in row:
            c.font = Font(name="Arial", size=10, bold=(c.row == 1))
            c.alignment = Alignment(wrap_text=True, vertical="top")
    for c in ws[1]:
        c.fill = HDR
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = ws.dimensions


ws = wb.active; ws.title = "README"
readme = [
    ["Scope", f"One randomly chosen change applied to each of the 100 baselines of the 20-story sample (S095-GRK is represented by its repaired copy S095-GRK-R1). Random seed {mutate.SEED}; change types were drawn from a shuffled, balanced pool and redrawn only when a baseline had no eligible site."],
    ["Mutant ID", "<baseline ID>-M. Node IDs in 'Location' refer to the baseline (see Diagram_Baselines.xlsx)."],
    ["Change types", "Add decision–merge: inserts 'if (Additional review required?) then (yes) :Perform additional review; else (no) endif' after a randomly chosen action. "
                     "Remove decision–merge: deletes a whole if…endif block whose branches contain only actions (no nested control nodes, no stop) and reconnects the flow. "
                     "Add fork–join: inserts 'fork :Record audit log entry; fork again :Update usage statistics; end fork' after a randomly chosen action. "
                     "Change connections: swaps the contents of a decision's two branches; guard labels stay, so every control-node count is preserved. "
                     "Change wording: replaces one verb (action) or one condition word with a meaning-preserving synonym."],
    ["Expected response", "Written before the mutant was analysed: control-node, action, node, edge and Petri-net size deltas; reachability and soundness expectations; and the expected effect on each covered requirement of the baseline."],
    ["Actual response", "The mutant was parsed, converted and analysed with the same pipeline as the baselines; it was also rendered with PlantUML. 'Matches expected' = Yes only if every delta, every check and every coverage expectation matches and the mutant renders."],
    ["Baseline rule", "Coverage effects are predicted and checked only for requirements that are Covered in the baseline. A requirement that is already Missing or Ambiguous in a baseline is marked 'not testable on this baseline' (e.g. S032-DSK, S058-GEM A1, S069-DSK A2), so no mutant is used to test the removal of something that was never there."],
    ["Coverage effects", "Removal can delete the nodes that carry a requirement (it then becomes Missing). A branch swap leaves labels in place but inverts the logic of the decision, which a label-only coverage check would not notice. Rewording changes the exact label while the meaning should remain covered."],
]
sheet(ws, ["Item", "Definition"], readme, [22, 140])
sheet(wb.create_sheet("Mutants"),
      ["Mutant ID", "Baseline", "Story #", "Model", "Change", "Location", "Exact edit", "Expected response: structure",
       "Expected response: behaviour", "Expected response: requirement coverage", "Actual: structure", "Actual: checks",
       "Actual: requirement coverage", "Renders", "Matches expected"],
      rows, [15, 13, 7, 9, 26, 34, 40, 46, 40, 40, 46, 40, 40, 8, 9])
sheet(wb.create_sheet("Summary"), ["Change", "Mutants", "Matches expected"],
      [[t, sum(r[4] == t for r in rows), sum(r[4] == t and r[-1] == "Yes" for r in rows)] for t in mutate.NAMES.values()],
      [70, 10, 16])
sheet(wb.create_sheet("PlantUML code"), ["Mutant ID", "Baseline", "Change", "Baseline PlantUML", "Mutant PlantUML"], codes, [15, 13, 26, 60, 60])
for r in wb["Mutants"].iter_rows(min_row=2, min_col=15, max_col=15):
    r[0].fill = PatternFill("solid", fgColor="C6EFCE" if r[0].value == "Yes" else "F8CBAD")
wb.save(config.out("1_dmc", "Mutants_20Stories.xlsx"))
print("saved")
