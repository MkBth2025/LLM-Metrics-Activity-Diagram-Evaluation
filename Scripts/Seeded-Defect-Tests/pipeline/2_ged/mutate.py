"""Round 2 (GED): identical copy, action/decision relabel, insertion, removal, connection change, ID renaming
(seed 707107), with known edit costs. Writes results/2_ged/Mutants_Round2_20Stories.xlsx and mutant_graphs.json.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json, random, copy, os, subprocess
from collections import Counter
import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter
import core, gcompare, mut2
from mut2 import NAMES, TYPES, dmc

D, REP = config.diagrams()
T = json.load(open(config.out("0_baselines", "tables.json")))
REM = {r[0]: r for r in T["rem"]}
base = []
for d in [x for x in D if x["set"] == "Sample20"] + [x for x in REP if x["set"] == "Sample20"]:
    bid = f"S{d['num']:03d}-{mut2.AB[d['model']]}" + ("-R1" if d.get("id_suffix") else "")
    if bid == "S095-GRK":
        continue
    g, left = mut2.graph_of(d["code"])
    base.append(dict(id=bid, num=d["num"], model=d["model"], code=d["code"], g=g))
base.sort(key=lambda b: (b["num"], list(mut2.AB).index(b["model"])))

rng = random.Random(mut2.SEED)
pool = (TYPES * 15)[:]
rng.shuffle(pool)


def removal_index(b, S, A):
    """Planned removal target from the baseline workbook; fall back to another covered action node."""
    r = REM[b["id"]]
    if r[3] in ("None in this diagram", "—"):
        return None, "baseline has no covered required action (not a removal baseline)"
    ids = [x.split(".")[-1] for x in r[4].split(", ") if x]
    for nid in ids:
        k = next(i for i, n in enumerate(A) if n["id"] == nid)
        if k in S["REMOVE"]:
            return k, f"planned removal target {r[3]} ({b['id']}.{nid})"
    for rid, typ, *_ in mut2.R[b["num"]]["items"]:
        st, labels, _ = mut2.COV[(b["id"], rid)]
        if typ == "Action" and st == "Covered":
            for k in S["REMOVE"]:
                if A[k]["label"] in labels:
                    return k, f"planned target {r[3]} cannot be removed cleanly; using covered action {rid} ({b['id']}.{A[k]['id']})"
    return None, "no covered required action can be removed cleanly"


rows, codes, graphs, cov_rows, brk_rows = [], [], {}, [], []
MUTDIR = config.out("2_ged", "mut2")  # mutant .puml (and .png) files
for b in base:
    kind = pool.pop(); note = ""
    lines, acts, decs, A, Dn, S, pred, succ = mut2.sites(b["id"], b["code"], b["g"])
    rem_k, rem_note = removal_index(b, S, A)
    ok = lambda k: (rem_k is not None) if k == "REMOVE" else bool(S[k])
    if not ok(kind):
        old = kind
        kind = rng.choice([k for k in TYPES if ok(k)])
        note = f"Drawn change '{NAMES[old]}' had no eligible site" + (f" ({rem_note})" if old == "REMOVE" else "") + f"; redrawn as '{NAMES[kind]}'."
    mcode, mg, edit, desc = mut2.mutate(b["id"], b["code"], b["g"], kind, rng, rem_k)
    if kind == "REMOVE":
        desc += f" Target: {rem_note}."
    mid = b["id"] + "-M2"
    g = b["g"]
    exp = mut2.expected_text(kind, g, edit)
    obs = gcompare.compare(g, mg)
    # text edit realises the intended graph edit?
    realised = "n/a (graph-level change)"
    if kind not in ("REDIRECT", "RENAME", "IDENT"):
        intended = copy.deepcopy(g)
        if kind in ("ACT_LABEL", "DEC_LABEL"):
            next(n for n in intended["nodes"] if n["id"] == edit["node"])["label"] = edit["new"]
        elif kind == "INSERT":
            intended["nodes"].append(dict(id="NEW", type="Action", label=mut2.INS_ACT))
            e = next(x for x in intended["edges"] if x["src"] == edit["pred"] and x["dst"] == edit["succ"])
            e["dst"] = "NEW"; intended["edges"].append(dict(id="ENEW", src="NEW", dst=edit["succ"], guard=""))
        elif kind == "REMOVE":
            intended["nodes"] = [n for n in intended["nodes"] if n["id"] != edit["node"]]
            intended["edges"] = [e for e in intended["edges"] if edit["node"] not in (e["src"], e["dst"])]
            intended["edges"].append(dict(id="ENEW", src=edit["pred"], dst=edit["succ"], guard=edit["g_in"]))
        realised = "Yes" if gcompare.compare(intended, mg)["ged_labelled"] == 0 else "NO"
    elif kind == "IDENT":
        realised = "Yes" if mcode == b["code"] else "NO"
    beh0 = mut2.behaviour(g); beh1 = mut2.behaviour(mg)
    # DMC script (uploaded) on PlantUML, where a PlantUML mutant exists
    if kind == "REDIRECT":
        dmc_sim, dmc_cons, renders = None, None, None
    else:
        a0, a1 = dmc.analyse_diagram(b["code"]), dmc.analyse_diagram(mcode)
        dmc_sim = dmc.skeleton_similarity(a0["skeleton"], a1["skeleton"]); dmc_cons = bool(a1["dmc_consistent"])
        p = MUTDIR / f"{mid}.puml"; p.write_text(mcode, encoding="utf-8")
        renders = config.render(p)
    covE = mut2.coverage_expect(b["id"], g, edit); covO = mut2.coverage_observed(b["id"], g, mg, edit)
    # ---- checks
    near = lambda x, y: abs(x - y) < 1e-9
    chk = {}
    chk["labelled cost"] = obs["ged_labelled"] == exp["ged_labelled"]
    chk["structure-only cost"] = (0 < obs["ged_unlabelled"] <= 2) if exp["ged_unlabelled"] is None else obs["ged_unlabelled"] == exp["ged_unlabelled"]
    chk["edit breakdown"] = {k: v for k, v in obs["breakdown"].items() if v} == exp["breakdown"]
    chk["labelled similarity"] = near(obs["sim_labelled"], exp["sim_labelled"])
    chk["structure-only similarity"] = obs["sim_unlabelled"] < 1 if exp["sim_unlabelled"] is None else near(obs["sim_unlabelled"], exp["sim_unlabelled"])
    chk["node-label overlap"] = near(obs["node_label_jaccard"], exp["node_label_jaccard"])
    chk["edge-label overlap"] = near(obs["edge_label_jaccard"], exp["edge_label_jaccard"])
    chk["node/edge counts"] = obs["n_nodes"][1] == exp["n_nodes"] and obs["n_edges"][1] == exp["n_edges"]
    io = obs["id_edge_overlap"]
    chk["ID-keyed overlap"] = {"IDENT": io == 1, "ACT_LABEL": io == 1, "DEC_LABEL": io == 1, "RENAME": io == 0,
                               "INSERT": io < 1, "REMOVE": io < 1,
                               "REDIRECT": near(io, (len(g["edges"]) - 1) / (len(g["edges"]) + 1))}[kind]
    if dmc_sim is not None:
        chk["DMC skeleton similarity = 1"] = dmc_sim == 1.0
        chk["PlantUML renders"] = renders
    chk["reachability & soundness kept"] = beh1 == beh0 == dict(unreachable=0, no_final=0, sound=True)
    chk["requirement coverage"] = covE == covO
    if realised != "n/a (graph-level change)":
        chk["text edit = intended graph edit"] = realised == "Yes"
    allok = all(v for v in chk.values() if v is not None)  # None = rendering not checked
    f3 = lambda x: f"{x:.4f}"
    exp_resp = {
        "IDENT": "Similarities should all be 1 and every edit cost 0.",
        "RENAME": "Similarities should remain 1 and costs 0 under ID-independent matching; only a naive ID-keyed comparison drops (to 0).",
        "ACT_LABEL": "Labelled cost = 1 (one node relabel); structure-only cost 0 and similarity 1; node-label and edge-label overlap drop by the relabelled node and its incident edges.",
        "DEC_LABEL": "Labelled cost = 1 (one decision relabel); structure-only cost 0 and similarity 1; node-label and edge-label overlap drop by the relabelled node and its incident edges.",
        "INSERT": "Costs reflect the known node and edge changes: 1 node insertion + 1 edge deletion + 2 edge insertions = 4 (labelled and structure-only); nodes +1, edges +1.",
        "REMOVE": "Costs reflect the known node and edge changes: 1 node deletion + 2 edge deletions + 1 edge insertion = 4 (labelled and structure-only); nodes −1, edges −1.",
        "REDIRECT": "Node costs 0 and node-label overlap 1; edge costs reflect one deletion + one insertion = 2; structure-only cost > 0 and ≤ 2; counts unchanged.",
    }[kind]
    exp_vals = (f"labelled cost {exp['ged_labelled']}; structure-only cost {exp['ged_unlabelled'] if exp['ged_unlabelled'] is not None else '>0, ≤2'}; "
                f"breakdown {exp['breakdown'] or 'none'}; labelled sim {f3(exp['sim_labelled'])}; structure-only sim "
                f"{f3(exp['sim_unlabelled']) if exp['sim_unlabelled'] is not None else '<1'}; node-label overlap {f3(exp['node_label_jaccard'])}; "
                f"edge-label overlap {f3(exp['edge_label_jaccard'])}; nodes {exp['n_nodes']}; edges {exp['n_edges']}; ID-keyed overlap {exp['id_edge_overlap']}; "
                f"DMC skeleton {exp['dmc_skeleton']}; no unreachable nodes, all reach a final, Petri net sound")
    obs_vals = (f"labelled cost {obs['ged_labelled']} (lower bound {obs['lb_labelled']}); structure-only cost {obs['ged_unlabelled']}; "
                f"breakdown { {k: v for k, v in obs['breakdown'].items() if v} or 'none'}; labelled sim {f3(obs['sim_labelled'])}; structure-only sim {f3(obs['sim_unlabelled'])}; "
                f"node-label overlap {f3(obs['node_label_jaccard'])}; edge-label overlap {f3(obs['edge_label_jaccard'])}; nodes {obs['n_nodes'][1]}; edges {obs['n_edges'][1]}; "
                f"ID-keyed overlap {f3(io)}; DMC skeleton {'n/a' if dmc_sim is None else f3(dmc_sim)}; "
                f"unreachable {beh1['unreachable']}, without path to final {beh1['no_final']}, sound {'yes' if beh1['sound'] else 'NO'}")
    rows.append([mid, b["id"], b["num"], b["model"], NAMES[kind], desc, note, exp_resp, exp_vals,
                 "; ".join(f"{k}: {v}" for k, v in covE.items()), obs_vals, "; ".join(f"{k}: {v}" for k, v in covO.items()),
                 "; ".join(f"{k} {config.yn(v, 'yes', 'NO')}" for k, v in chk.items()), "Yes" if allok else "NO"])
    brk_rows.append([mid, NAMES[kind], len(g["nodes"]), len(g["edges"]), obs["n_nodes"][1], obs["n_edges"][1]] +
                    [obs["breakdown"].get(k, 0) for k in ("node_insertion", "node_deletion", "node_relabel", "edge_insertion", "edge_deletion", "edge_relabel")] +
                    [obs["ged_labelled"], obs["lb_labelled"], obs["ged_unlabelled"], round(obs["sim_labelled"], 4), round(obs["sim_unlabelled"], 4),
                     round(obs["node_label_jaccard"], 4), round(obs["edge_label_jaccard"], 4), round(io, 4), None if dmc_sim is None else round(dmc_sim, 4)])
    codes.append([mid, b["id"], NAMES[kind], b["code"], mcode if kind != "REDIRECT" else "n/a — graph-level change (see graph JSON)"])
    graphs[mid] = dict(baseline=b["id"], change=NAMES[kind], edit=edit, graph=mg)

json.dump(dict(rows=rows, brk=brk_rows), open(config.out("2_ged", "mut2_rows.json"), "w"), default=str)
json.dump(graphs, open(config.out("2_ged", "mutant_graphs.json"), "w"), indent=1)
print(Counter(r[4] for r in rows))
print("all match:", sum(r[-1] == "Yes" for r in rows), "/", len(rows))
for r in rows:
    if r[-1] != "Yes":
        print(r[0], r[4], "|", r[12], "\n   EXP", r[8], "\n   OBS", r[10], "\n   COV", r[9], "|", r[11])
for r in rows:
    if r[6]:
        print("REDRAW", r[0], r[6])

# ------------------------------------------------------------------ workbook
wb = openpyxl.Workbook(); HDR = PatternFill("solid", fgColor="D9E1F2")
def sheet(title, header, data, widths, flag=(), first=False):
    ws = wb.active if first else wb.create_sheet(title); ws.title = title
    ws.append(header)
    for r in data: ws.append(r)
    for row in ws.iter_rows():
        for c in row:
            c.font = Font(name="Arial", size=10, bold=(c.row == 1)); c.alignment = Alignment(wrap_text=True, vertical="top")
    for c in ws[1]: c.fill = HDR
    for i, w in enumerate(widths, 1): ws.column_dimensions[get_column_letter(i)].width = w
    for ci in flag:
        for row in ws.iter_rows(min_row=2, min_col=ci, max_col=ci):
            row[0].fill = PatternFill("solid", fgColor="C6EFCE" if row[0].value == "Yes" else "F8CBAD")
    ws.freeze_panes = "B2"; ws.auto_filter.ref = ws.dimensions
readme = [
 ["Scope", f"A fresh round of changes: one randomly chosen change per baseline of the 20-story sample (100 baselines; S095-GRK is represented by its repaired copy S095-GRK-R1). Random seed {mut2.SEED}; change types drawn from a shuffled pool of the seven types (15 each) and redrawn only when a baseline had no eligible site."],
 ["Mutant ID", "<baseline ID>-M2. Node IDs in the descriptions refer to the baseline graphs (Diagram_Baselines.xlsx)."],
 ["Where the change is made", "Label replacements, insertion, removal and the identical copy are edited in the PlantUML text; the text is re-parsed and checked to equal the intended graph edit exactly. ID renaming and the connection change are made on the labelled graph: PlantUML has no node IDs, and a single arbitrary edge change cannot be written in its block syntax. Their graphs are in mutant_graphs.json."],
 ["Change details", f"Action relabel: one action gets the text '{mut2.NEW_ACT}'. Decision relabel: one decision gets '{mut2.NEW_DEC}'. Insertion: '{mut2.INS_ACT}' after an action that sits in a sequence (followed by an action or stop). Removal: the baseline's planned removal target (a covered required action, from the 'Removal targets' sheet of Diagram_Baselines.xlsx), only where it has one predecessor and one successor and no parallel edge would be created. Connection change: an edge into a merge (in-degree ≥ 2) is redirected to the merge's successor, so every node stays reachable. ID renaming: every node ID replaced by a random hex ID, node and edge order shuffled."],
 ["Comparison (observed)", "ID-independent: node mapping by Hungarian matching with neighbourhood and Weisfeiler-Lehman tie-breaking, individualisation-refinement for symmetric sub-flows, and pairwise local search. Before use it recovered 495/495 random ID-renamed copies of the baselines at cost 0 (independent seeds)."],
 ["Cost model", "Unit costs: node insertion, deletion and relabel; edge insertion, deletion and guard relabel. Type changes are not substitutions. Labelled cost uses labels and guards; structure-only cost uses node types only. Reported costs are the cheapest induced edit path found (an upper bound on exact edit distance), with a simple lower bound."],
 ["Similarities", "Labelled / structure-only similarity = 1 − cost / (|V1| + |V2| + |E1| + |E2|). Node-label overlap and edge-label overlap = multiset Jaccard of (type, label) and of (source label, target label, guard). ID-keyed overlap = Jaccard of edges keyed by node IDs (the naive comparison). DMC skeleton similarity = the uploaded dmc_analysis.py measure, where a PlantUML mutant exists."],
 ["Expected response", "Derived from the specified edit alone, before the mutant was analysed: exact costs and breakdown, similarities computed from the expected sizes, label overlaps obtained by applying the edit to the baseline label multisets, ID-keyed overlap, DMC skeleton similarity, behaviour (no unreachable nodes, every node reaches a final node, Petri net sound) and the effect on every requirement covered in the baseline."],
 ["Baseline rule", "Requirements already Missing or Ambiguous in a baseline are 'not testable on this baseline'. Removal only uses covered required actions; a baseline without one (S032-DSK) cannot receive a removal and is redrawn."],
]
sheet("README", ["Item", "Detail"], readme, [24, 140], first=True)
summ = []
for k in TYPES:
    s = [r for r in rows if r[4] == NAMES[k]]
    summ.append([NAMES[k], len(s), sum(r[-1] == "Yes" for r in s)])
summ.append(["All changes", len(rows), sum(r[-1] == "Yes" for r in rows)])
sheet("Summary", ["Change", "Mutants", "Expected response confirmed"], summ, [70, 10, 14])
sheet("Mutants", ["Mutant", "Baseline", "Story #", "Model", "Change", "Exact edit", "Assignment note", "Expected response",
                  "Expected values", "Expected requirement coverage", "Observed values", "Observed requirement coverage", "Checks", "Expected response confirmed"],
      rows, [15, 13, 7, 9, 28, 48, 24, 40, 60, 34, 60, 34, 48, 10], flag=(14,))
sheet("Costs and similarities", ["Mutant", "Change", "Baseline nodes", "Baseline edges", "Mutant nodes", "Mutant edges", "Node insertions", "Node deletions",
                                 "Node relabels", "Edge insertions", "Edge deletions", "Edge guard relabels", "Labelled cost", "Lower bound", "Structure-only cost",
                                 "Labelled similarity", "Structure-only similarity", "Node-label overlap", "Edge-label overlap", "ID-keyed overlap", "DMC skeleton similarity"],
      brk_rows, [15, 28] + [9] * 19)
sheet("PlantUML code", ["Mutant", "Baseline", "Change", "Baseline PlantUML", "Mutant PlantUML"], codes, [15, 13, 28, 60, 60])
wb.save(config.out("2_ged", "Mutants_Round2_20Stories.xlsx")); print("saved")
