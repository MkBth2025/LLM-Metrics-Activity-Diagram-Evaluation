"""Round 6 (FR/BR): unreachable action, reconnection, closed loop without exit, restored exit, isolated action,
label/display-only change (seed 141421). Writes results/6_frbr/Mutants_Round6_Reachability_20Stories.xlsx.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json, random, os, subprocess, sys
from collections import Counter
import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter
import core, mut2

import dmc_analysis as dmc
import ged_analysis as gedmod

SEED = 141421
TYPES = ["UNREACHABLE", "RECONNECT", "CLOSED_LOOP", "RESTORE_EXIT", "ISOLATED", "LABELS_DISPLAY"]
NAMES = {"UNREACHABLE": "Add an action with no route from the start, but with an outgoing route to the final node",
         "RECONNECT": "Reconnect that action so it becomes reachable from the start",
         "CLOSED_LOOP": "Create a reachable branch entering a closed loop with no route to an explicit final node",
         "RESTORE_EXIT": "Restore an exit from that branch to the final node",
         "ISOLATED": "Add an isolated action with neither incoming nor outgoing connections",
         "LABELS_DISPLAY": "Change only labels or display settings"}
ORPHAN, ISO = "Run orphan maintenance task", "Isolated archive step"
LOOP = ["if (Enter maintenance loop?) then (yes)", "  repeat", "    :Poll maintenance status;", "  repeat while (Still in maintenance?) is (yes)", "  kill",
        "else (no)", "endif"]
DISPLAY = ["skinparam ActivityBackgroundColor #EEF5FF", "skinparam ActivityBorderColor #3A6EA5"]

D, REP = config.diagrams()
base = []
for d in [x for x in D if x["set"] == "Sample20"] + [x for x in REP if x["set"] == "Sample20"]:
    bid = f"S{d['num']:03d}-{mut2.AB[d['model']]}" + ("-R1" if d.get("id_suffix") else "")
    if bid == "S095-GRK":
        continue
    g, _ = mut2.graph_of(d["code"])
    base.append(dict(id=bid, num=d["num"], model=d["model"], code=d["code"], g=g))
base.sort(key=lambda b: (b["num"], list(mut2.AB).index(b["model"])))
rng = random.Random(SEED)
pool = TYPES * 17; rng.shuffle(pool)


def ind(line):
    return line[:len(line) - len(line.lstrip())]


def measure_core(code):
    g, left = mut2.graph_of(code)
    cg = mut2.as_core(g); un, nf, sk = core.reachability(cg)
    for nid, _ in left:
        if nid not in nf:
            nf.append(nid)
    pa = core.analyse_petri(core.to_petri(cg, left)); n = len(g["nodes"])
    return dict(n=n, e=len(g["edges"]), unreach=len(un), nofinal=len(nf), FR=(n - len(un)) / n, BR=(n - len(nf)) / n, sound=pa["sound"],
                option=pa["option_to_complete"], dead=len(pa["dead_transitions"]), un_ids=un, nf_ids=nf)


def measure_ged(code):
    g = gedmod.parse_diagram(code)[0]
    succ = {i: [] for i in range(g.n)}; pred = {i: [] for i in range(g.n)}
    for u, v, _ in g.edges:
        succ[u].append(v); pred[v].append(u)
    st = [i for i, t in enumerate(g.types) if t == "start"]; fin = [i for i, t in enumerate(g.types) if t == "stop"]
    def bfs(src, nb):
        seen = set(src); q = list(src)
        while q:
            x = q.pop()
            for y in nb[x]:
                if y not in seen:
                    seen.add(y); q.append(y)
        return seen
    f, b = bfs(st, succ), bfs(fin, pred)
    return dict(n=g.n, unreach=g.n - len(f), nofinal=g.n - len(b), FR=len(f) / g.n, BR=len(b) / g.n)


def seq_points(b):
    g, lines = b["g"], b["code"].split("\n")
    acts = mut2.action_lines(lines); A = [n for n in g["nodes"] if n["type"] == "Action"]
    outs = Counter(e["src"] for e in g["edges"]); succ = {e["src"]: e for e in g["edges"]}
    pts = []
    for k, (a, e_, back) in enumerate(acts):
        if back or outs[A[k]["id"]] != 1 or succ[A[k]["id"]]["guard"]:
            continue
        nxt = next((l.strip().lower() for l in lines[e_ + 1:] if l.strip()), "")
        if nxt.startswith(":") or nxt in ("stop", "end"):
            pts.append((k, a, e_, A[k]))
    return lines, acts, A, pts


def end_index(lines):
    return max(i for i, l in enumerate(lines) if l.strip().lower().startswith("@enduml"))


EXP_TXT = {
 "UNREACHABLE": "Forward reachability drops: the new action and its final node cannot be reached from the start; backward reachability stays complete because both lead to an explicit final node.",
 "RECONNECT": "Starting from the unreachable version, reconnecting the action into the main flow makes every node reachable again: FR returns to 1 (BR stays 1).",
 "CLOSED_LOOP": "Backward reachability drops: the loop nodes are reachable but have no route to an explicit final node; forward reachability stays complete.",
 "RESTORE_EXIT": "Starting from the closed-loop version, restoring the loop's exit to the final node gives every node a route to a final node: BR returns to the verified expected value (1).",
 "ISOLATED": "Both measures drop by one node: the isolated action is neither reachable from the start nor able to reach a final node.",
 "LABELS_DISPLAY": "FR and BR remain unchanged (1): labels and display settings do not affect connections.",
}

rows, codes = [], []
MUTDIR = config.out("6_frbr", "mut6")  # mutant .puml (and .png) files
for b in base:
    kind = pool.pop(); note = ""
    lines, acts, A, pts = seq_points(b)
    if kind in ("RECONNECT", "CLOSED_LOOP", "RESTORE_EXIT") and not pts:
        old = kind; kind = rng.choice(["UNREACHABLE", "ISOLATED", "LABELS_DISPLAY"])
        note = f"Drawn change '{NAMES[old]}' had no sequence point; redrawn as '{NAMES[kind]}'."
    L = list(lines); inc = None; ei = end_index(L)
    m0c, m0g = measure_core(b["code"]), measure_ged(b["code"])
    N, Ng = m0c["n"], m0g["n"]
    if kind in ("UNREACHABLE", "RECONNECT"):
        unr = L[:ei] + [f":{ORPHAN};", "stop"] + L[ei:]
        if kind == "UNREACHABLE":
            L = unr
            desc = f"Appended ':{ORPHAN};' followed by 'stop' after the diagram's final stop (line {ei + 1}): a new flow with no incoming connection that ends in its own final node."
            ec = dict(n=N + 2, unreach=2, nofinal=0); eg = dict(n=Ng + 2, unreach=2, nofinal=0); sound = False
        else:
            inc = "\n".join(unr)
            k, a, e_, nd = rng.choice(pts)
            L = L[:e_ + 1] + [f"{ind(L[a])}:{ORPHAN};"] + L[e_ + 1:]
            desc = (f"Unreachable version: ':{ORPHAN}; stop' appended after the final stop. Reconnected version: the action moved into the main flow after "
                    f"{b['id']}.{nd['id']} '{nd['label']}' (line {e_ + 1}), so it is reached from the start and continues to the final node; its separate stop is dropped.")
            ec = dict(n=N + 1, unreach=0, nofinal=0); eg = dict(n=Ng + 1, unreach=0, nofinal=0); sound = True
            ec_inc = dict(n=N + 2, unreach=2, nofinal=0); eg_inc = dict(n=Ng + 2, unreach=2, nofinal=0)
    elif kind in ("CLOSED_LOOP", "RESTORE_EXIT"):
        k, a, e_, nd = rng.choice(pts); i0 = ind(L[a])
        closed = L[:e_ + 1] + [i0 + x for x in LOOP] + L[e_ + 1:]
        if kind == "CLOSED_LOOP":
            L = closed
            desc = (f"Inserted after {b['id']}.{nd['id']} '{nd['label']}' (line {e_ + 1}): if (Enter maintenance loop?) then (yes) repeat :Poll maintenance status; "
                    f"repeat while (Still in maintenance?) is (yes) kill else (no) endif — the yes-branch is reachable and loops with no route to an explicit final node.")
            ec = dict(n=N + 4, unreach=0, nofinal=3); eg = dict(n=Ng + 5, unreach=0, nofinal=4); sound = False
        else:
            inc = "\n".join(closed)
            L = [x for x in closed if x.strip() != "kill" or not x.startswith(i0 + "  kill")]
            L = closed[:]; L.remove(i0 + "  kill")
            desc = (f"Closed-loop version: the maintenance branch inserted after {b['id']}.{nd['id']} '{nd['label']}' (line {e_ + 1}), ending in 'kill'. "
                    f"Restored version: 'kill' removed, so the loop exit rejoins the flow at a new merge and reaches the final node.")
            ec = dict(n=N + 5, unreach=0, nofinal=0); eg = dict(n=Ng + 5, unreach=0, nofinal=0); sound = True
            ec_inc = dict(n=N + 4, unreach=0, nofinal=3); eg_inc = dict(n=Ng + 5, unreach=0, nofinal=4)
    elif kind == "ISOLATED":
        L = L[:ei] + [f":{ISO};"] + L[ei:]
        desc = f"Appended ':{ISO};' as the last statement after the diagram's final stop (line {ei + 1}): no incoming and no outgoing connection."
        ec = dict(n=N + 1, unreach=1, nofinal=1); eg = dict(n=Ng + 1, unreach=1, nofinal=1); sound = False
    else:
        k = rng.choice([i for i, x in enumerate(acts) if not x[2]]); a, e_, _ = acts[k]
        L = L[:a] + [f"{ind(L[a])}:{mut2.NEW_ACT};"] + L[e_ + 1:]
        si = next(i for i, l in enumerate(L) if l.strip().lower().startswith("@startuml"))
        L = L[:si + 1] + DISPLAY + L[si + 1:]
        desc = f"Relabelled {b['id']}.{A[k]['id']} '{A[k]['label']}' → '{mut2.NEW_ACT}' and added display settings ({'; '.join(DISPLAY)}); no connection changed."
        ec = dict(n=N, unreach=0, nofinal=0); eg = dict(n=Ng, unreach=0, nofinal=0); sound = True
    mcode = "\n".join(L); mid = b["id"] + "-M6"
    mc, mgd = measure_core(mcode), measure_ged(mcode)
    fr = lambda d: (d["n"] - d["unreach"]) / d["n"]; br = lambda d: (d["n"] - d["nofinal"]) / d["n"]
    chk = {"baseline FR = BR = 1": m0c["FR"] == m0c["BR"] == 1 and m0g["FR"] == m0g["BR"] == 1,
           "node count, unreachable and no-final counts as expected (baseline parser)": (mc["n"], mc["unreach"], mc["nofinal"]) == (ec["n"], ec["unreach"], ec["nofinal"]),
           "same under the GED parser": (mgd["n"], mgd["unreach"], mgd["nofinal"]) == (eg["n"], eg["unreach"], eg["nofinal"]),
           "Petri-net soundness as expected": mc["sound"] == sound}
    if inc:
        ic, ig = measure_core(inc), measure_ged(inc)
        chk["first version as expected (both parsers)"] = (ic["n"], ic["unreach"], ic["nofinal"]) == (ec_inc["n"], ec_inc["unreach"], ec_inc["nofinal"]) and \
            (ig["n"], ig["unreach"], ig["nofinal"]) == (eg_inc["n"], eg_inc["unreach"], eg_inc["nofinal"]) and not ic["sound"]
    if kind == "LABELS_DISPLAY":
        chk["graph unchanged apart from one label"] = mc["e"] == m0c["e"]
    if kind == "CLOSED_LOOP":
        chk["closed loop: option to complete fails (livelock), no dead transition"] = (not mc["option"]) and mc["dead"] == 0
    if kind in ("UNREACHABLE", "ISOLATED"):
        chk["unreachable action never fires (dead transition)"] = mc["dead"] >= 1
    a1 = dmc.analyse_diagram(mcode)
    dmc_info = "consistent" if a1["dmc_consistent"] else f"inconsistent ({a1['errors'] or a1['warnings']})"
    if kind not in ("UNREACHABLE", "ISOLATED"):
        chk["DMC-consistent"] = bool(a1["dmc_consistent"])
    for nm, code in ([(mid, mcode)] + ([(mid + "-first", inc)] if inc else [])):
        p = MUTDIR / f"{nm}.puml"; p.write_text(code, encoding="utf-8")
        chk[f"renders ({'first version' if nm.endswith('first') else 'mutant'})"] = config.render(p)
    allok = all(v for v in chk.values() if v is not None)  # None = rendering not checked
    f3 = lambda x: f"{x:.3f}"
    def line(tag, c, g_):
        return (f"{tag}: nodes {c['n']} (GED {g_['n']}); unreachable {c['unreach']} (GED {g_['unreach']}); no route to final {c['nofinal']} (GED {g_['nofinal']}); "
                f"FR {f3(fr(c))} (GED {f3(fr(g_))}); BR {f3(br(c))} (GED {f3(br(g_))})")
    exp_vals = f"Baseline: nodes {N} (GED {Ng}); FR = BR = 1. " + (line("First version", ec_inc, eg_inc) + ". " if inc else "") + line("Expected", ec, eg) + \
        f". Petri net {'sound' if sound else 'unsound'}."
    obs_vals = (line("First version", ic, ig) + ". " if inc else "") + line("Observed", mc, mgd) + f". Petri net {'sound' if mc['sound'] else 'unsound'}."
    rows.append([mid, b["id"], b["num"], b["model"], NAMES[kind], desc, note, EXP_TXT[kind], exp_vals, obs_vals,
                 N, round(fr(ec), 4), round(br(ec), 4), round(mc["FR"], 4), round(mc["BR"], 4), round(fr(eg), 4), round(br(eg), 4), round(mgd["FR"], 4), round(mgd["BR"], 4),
                 ", ".join(f"{mid}:{x}" for x in mc["un_ids"]) or "none", ", ".join(f"{mid}:{x}" for x in mc["nf_ids"]) or "none",
                 "; ".join(f"{k}: {config.yn(v, 'yes', 'NO')}" for k, v in chk.items()), dmc_info, "Yes" if allok else "NO"])
    codes.append([mid, b["id"], NAMES[kind], b["code"], inc or "—", mcode])

json.dump(dict(rows=rows), open(config.out("6_frbr", "mut6_rows.json"), "w"))
print(Counter(r[4] for r in rows)); print("confirmed:", sum(r[-1] == "Yes" for r in rows), "/", len(rows))
for r in rows:
    if r[-1] != "Yes":
        print("FAIL", r[0], r[4], r[21], "\n  ", r[8], "\n  ", r[9])

wb = openpyxl.Workbook(); HDR = PatternFill("solid", fgColor="D9E1F2")
def sheet(title, header, data, widths, flag=(), first=False):
    ws = wb.active if first else wb.create_sheet(title); ws.title = title
    ws.append(header)
    for r in data: ws.append(r)
    for row in ws.iter_rows():
        for c_ in row:
            c_.font = Font(name="Arial", size=10, bold=(c_.row == 1)); c_.alignment = Alignment(wrap_text=True, vertical="top")
    for c_ in ws[1]: c_.fill = HDR
    for i, w in enumerate(widths, 1): ws.column_dimensions[get_column_letter(i)].width = w
    for ci in flag:
        for row in ws.iter_rows(min_row=2, min_col=ci, max_col=ci):
            row[0].fill = PatternFill("solid", fgColor="C6EFCE" if row[0].value == "Yes" else "F8CBAD")
    ws.freeze_panes = "B2"; ws.auto_filter.ref = ws.dimensions
readme = [
 ["Scope", f"A fresh round: one randomly chosen change per baseline of the 20-story sample (100 baselines; S095-GRK represented by S095-GRK-R1). Seed {SEED}; shuffled pool of the six types (17 each)."],
 ["Measures", "FR (forward reachability) = share of nodes reachable from the start node. BR (backward reachability) = share of nodes with a path to an explicit final node (stop/end; kill/detach and open ends are not explicit finals). All 100 baselines have FR = BR = 1 (verified)."],
 ["Two parsers", "Expected and observed values are given for the baseline graph pipeline and for the uploaded GED script's parser. They differ only for the closed loop: the GED parser represents 'kill' as an extra terminate node (a sink that is not an explicit final), so the closed-loop version has one more node and one more node without a route to a final."],
 ["Change details", f"Unreachable action: ':{ORPHAN}; stop' appended after the diagram's final stop — PlantUML starts a new, unconnected flow, so the action has no incoming connection but an outgoing route to its own final node (2 unreachable nodes). Reconnect: from that unreachable version, the action is moved into the main flow at a sequence point (its separate stop dropped). Closed loop: an if-branch containing repeat :Poll maintenance status; repeat while (Still in maintenance?) is (yes) followed by kill — reachable, but the loop has no route to an explicit final. Restore exit: from that closed-loop version, 'kill' is removed so the loop exit rejoins the flow at a new merge. Isolated action: ':{ISO};' as the last statement after the final stop. Labels/display: one action relabelled and two skinparam display settings added."],
 ["Expected response", "Stated per change and quantified as node counts, unreachable / no-route-to-final counts, FR and BR (both parsers), plus Petri-net soundness: unreachable and isolated actions give dead transitions; the closed loop gives a livelock (option to complete fails); reconnected, restored and relabelled versions are sound."],
 ["Checks", "Each mutant (and each first version) is parsed with both parsers and must reproduce the expected counts exactly; soundness must be as expected; all versions render. Mutants other than unreachable/isolated additions must stay DMC-consistent. For unreachable and isolated additions the DMC result is recorded as information: where the diagram ends in an if-block whose branches all stop, the DMC script reports DEAD_MERGE for the appended statements — a correct detection of the unreachable code, not a defect."],
]
sheet("README", ["Item", "Detail"], readme, [20, 140], first=True)
summ = [[NAMES[k], sum(r[4] == NAMES[k] for r in rows), sum(r[4] == NAMES[k] and r[-1] == "Yes" for r in rows),
         ", ".join(sorted({f"{r[11]:.3f}" for r in rows if r[4] == NAMES[k]}))[:60], ", ".join(sorted({f"{r[12]:.3f}" for r in rows if r[4] == NAMES[k]}))[:60]] for k in TYPES]
summ.append(["All", len(rows), sum(r[-1] == "Yes" for r in rows), "", ""])
sheet("Summary", ["Change", "Mutants", "Expected response confirmed", "Expected FR values (baseline parser)", "Expected BR values (baseline parser)"], summ, [70, 9, 12, 40, 40])
sheet("Mutants", ["Mutant", "Baseline", "Story #", "Model", "Change", "Exact edit", "Assignment note", "Expected response", "Expected values", "Observed values",
                  "Baseline nodes", "Expected FR", "Expected BR", "Observed FR", "Observed BR", "Expected FR (GED parser)", "Expected BR (GED parser)",
                  "Observed FR (GED parser)", "Observed BR (GED parser)", "Unreachable nodes (observed)", "Nodes without route to final (observed)", "Checks",
                  "DMC script (information)", "Expected response confirmed"], rows, [15, 13, 7, 9, 30, 52, 20, 42, 56, 56] + [8] * 9 + [20, 24, 46, 26, 10], flag=(24,))
sheet("PlantUML code", ["Mutant", "Baseline", "Change", "Baseline PlantUML", "First version (reconnect / restore exit)", "Mutant PlantUML"], codes, [15, 13, 30, 55, 55, 55])
wb.save(config.out("6_frbr", "Mutants_Round6_Reachability_20Stories.xlsx")); print("saved")
