"""Round 3 (TJS): sequence insertion, new-sequence branch, removal of a unique branch, label-only change,
duplicate-sequence branch (seed 31415), with expected path sets. Writes results/3_tjs/Mutants_Round3_20Stories.xlsx.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json, random, re, os, subprocess, sys
from collections import Counter
import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter
import core, mut2, mut3
from mut3 import NAMES, TYPES

import dmc_analysis as dmc
import ged_analysis as gedmod

D, REP = config.diagrams()
base = []
for d in [x for x in D if x["set"] == "Sample20"] + [x for x in REP if x["set"] == "Sample20"]:
    bid = f"S{d['num']:03d}-{mut2.AB[d['model']]}" + ("-R1" if d.get("id_suffix") else "")
    if bid == "S095-GRK":
        continue
    g, _ = mut2.graph_of(d["code"])
    base.append(dict(id=bid, num=d["num"], model=d["model"], code=d["code"], g=g))
base.sort(key=lambda b: (b["num"], list(mut2.AB).index(b["model"])))
rng = random.Random(mut3.SEED)
pool = TYPES * 20; rng.shuffle(pool)


def lab_of(line, word):
    m = re.search(word + r"\s*\(([^()]*)\)\s*$", line.strip(), re.I)
    return m.group(1) if m else None


def sites(b):
    code, g = b["code"], b["g"]; lines = code.split("\n")
    acts = mut2.action_lines(lines); A = [n for n in g["nodes"] if n["type"] == "Action"]
    Dn = [n for n in g["nodes"] if n["type"] == "Decision"]; decs = mut2.decision_lines(lines)
    P_ids = mut3.id_paths(g); P = mut3.type_paths(g)
    outs = Counter(e["src"] for e in g["edges"])
    S = {}
    # trunk insertion
    trunk = []
    for k, (a, e_, back) in enumerate(acts):
        nid = A[k]["id"]
        if back or outs[nid] != 1 or not all(nid in p for p in P_ids):
            continue
        nxt = next((l.strip().lower() for l in lines[e_ + 1:] if l.strip()), "")
        oe = next(x for x in g["edges"] if x["src"] == nid)
        if (nxt.startswith(":") or nxt in ("stop", "end")) and oe["guard"] == "":
            trunk.append(k)
    S["INS_TRUNK"] = trunk
    blocks = []
    for bl in mut3.if_blocks(lines):
        if bl["else_"] is None or bl["elseif"] or bl["term"] or mut2.raw_cond(lines[bl["start"]]) is None:
            continue
        if not re.match(r"^\s*if\s*\(.*\)\s*then", lines[bl["start"]], re.I):
            continue
        d = Dn[decs.index(bl["start"])]["id"]; m = mut3.ipdom(g, d)
        if m is None or next(n for n in g["nodes"] if n["id"] == m)["type"] != "Merge":
            continue
        bl.update(d=d, m=m); blocks.append(bl)
    # add genuinely new branch
    S["ADD_NEW"] = []
    for bl in blocks:
        for body in mut3.NEW_BODIES:
            eg = mut3.g_add_case(g, bl["d"], bl["m"], mut3.body_types(body))
            P2 = mut3.type_paths(eg)
            if P2 - P and P <= P2:
                S["ADD_NEW"].append((bl, body)); break
    # duplicate branch
    S["ADD_DUP"] = []
    for bl in blocks:
        for side, (a, z) in (("then", (bl["start"] + 1, bl["else_"])), ("else", (bl["else_"] + 1, bl["end"]))):
            ok, k = mut3.simple_body(lines, a, z)
            if ok and k >= 1:
                body = [f":Alternative step {i + 1};" for i in range(k)]
                eg = mut3.g_add_case(g, bl["d"], bl["m"], mut3.body_types(body))
                if mut3.type_paths(eg) == P:
                    S["ADD_DUP"].append((bl, side, body))
    # remove a branch contributing a unique sequence
    S["REMOVE_UNIQUE"] = []
    typ = {n["id"]: n["type"] for n in g["nodes"]}
    for bl in blocks:
        ok, k = mut3.simple_body(lines, bl["else_"] + 1, bl["end"])
        if not ok or k < 1:
            continue
        idx = [i for i, (a, e_, back) in enumerate(acts) if bl["else_"] < a < bl["end"]]
        chain = [A[i]["id"] for i in idx]
        through = {tuple(typ.get(x, x) for x in p) for p in P_ids if any(c in p for c in chain)}
        avoid = {tuple(typ.get(x, x) for x in p) for p in P_ids if not any(c in p for c in chain)}
        if through - avoid:
            S["REMOVE_UNIQUE"].append((bl, chain, through - avoid))
    S["LABELS"] = [1] if any(not x[2] for x in acts) and decs else []
    return lines, acts, A, decs, Dn, P, S


def edit(b, kind, lines, acts, A, decs, Dn, S):
    g = b["g"]; L = list(lines)
    if kind == "INS_TRUNK":
        k = rng.choice(S[kind]); a, e_, _ = acts[k]; ind = L[a][:len(L[a]) - len(L[a].lstrip())]
        L = L[:e_ + 1] + [f"{ind}:{mut3.INS};"] + L[e_ + 1:]
        eg = mut3.g_insert_after(g, A[k]["id"])
        desc = f"Inserted ':{mut3.INS};' after trunk action {b['id']}.{A[k]['id']} '{A[k]['label']}' (line {e_ + 1}); this action lies on every start-to-final path."
    elif kind in ("ADD_NEW", "ADD_DUP"):
        if kind == "ADD_NEW":
            bl, body = rng.choice(S[kind]); clab = "Other"; extra = "a branch with a nested decision (new node-type sequence)"
        else:
            bl, side, body = rng.choice(S[kind]); clab = "Alternative"; extra = f"a branch with the same node types as the existing {side}-branch ({len(body)} action{'s' if len(body) > 1 else ''})"
        s0, e0, z0 = bl["start"], bl["else_"], bl["end"]
        ind = L[s0][:len(L[s0]) - len(L[s0].lstrip())]
        cond = mut2.raw_cond(L[s0]); tl = lab_of(L[s0], "then") or "yes"; el = lab_of(L[e0], "else") or "no"
        newcase = [f"{ind}case ({clab})"] + [f"{ind}  {x}" for x in body] + [f"{ind}endswitch"]
        L = L[:s0] + [f"{ind}switch ({cond})", f"{ind}case ({tl})"] + L[s0 + 1:e0] + [f"{ind}case ({el})"] + L[e0 + 1:z0] + newcase + L[z0 + 1:]
        eg = mut3.g_add_case(g, bl["d"], bl["m"], mut3.body_types(body))
        dn = next(n for n in g["nodes"] if n["id"] == bl["d"])
        desc = (f"Rewrote if…else…endif on decision {b['id']}.{bl['d']} '{dn['label']}' (lines {s0 + 1}-{z0 + 1}) as an equivalent "
                f"switch with cases ({tl}) and ({el}) — same decision, branches and merge — and added case ({clab}) with {extra}: "
                + " ".join(body))
    elif kind == "REMOVE_UNIQUE":
        bl, chain, uniq = rng.choice(S[kind])
        L = L[:bl["else_"]] + L[bl["end"]:]
        eg = mut3.g_remove_chain(g, bl["d"], chain, bl["m"])
        dn = next(n for n in g["nodes"] if n["id"] == bl["d"])
        labs = [next(n["label"] for n in g["nodes"] if n["id"] == c) for c in chain]
        desc = (f"Removed the else-branch of decision {b['id']}.{bl['d']} '{dn['label']}' (lines {bl['else_'] + 1}-{bl['end']}: "
                f"{'; '.join(labs)}); the decision now continues straight to its merge on the false path. "
                f"The branch contributed {len(uniq)} node-type sequence(s) found on no other path.")
    else:
        ka = rng.choice([i for i, x in enumerate(acts) if not x[2]]); kd = rng.randrange(len(decs))
        a, e_, _ = acts[ka]; ind = L[a][:len(L[a]) - len(L[a].lstrip())]
        L = L[:a] + [f"{ind}:{mut2.NEW_ACT};"] + L[e_ + 1:]
        dl = decs[kd] - (e_ - a if decs[kd] > e_ else 0)
        rc = mut2.raw_cond(L[dl]); L[dl] = L[dl].replace(f"({rc})", f"({mut2.NEW_DEC})", 1)
        eg = mut3.g_relabel(g, {A[ka]["id"]: mut2.NEW_ACT, Dn[kd]["id"]: mut2.NEW_DEC})
        desc = (f"Relabelled action {b['id']}.{A[ka]['id']} '{A[ka]['label']}' → '{mut2.NEW_ACT}' and decision "
                f"{b['id']}.{Dn[kd]['id']} '{Dn[kd]['label']}' → '{mut2.NEW_DEC}'; nothing else changed.")
    return "\n".join(L), eg, desc


EXP_TXT = {
 "INS_TRUNK": "Every start-to-final path passes the insertion point, so every path gains one Action at that position: the path set changes completely unless a lengthened path coincides with an existing one; calculate intersection and union.",
 "ADD_NEW": "The path set grows: all existing paths are kept and the new branch adds node-type sequences not present before; intersection = original paths, union = original + new.",
 "REMOVE_UNIQUE": "The path set changes: the sequences that only the removed branch produced disappear, and the now-empty false path may add a sequence; calculate intersection and union.",
 "LABELS": "TJS remains 1: labels do not enter node-type paths (intersection = union = original path set).",
 "ADD_DUP": "TJS remains 1: the new branch only repeats node-type sequences that already exist (intersection = union = original path set), although the number of concrete paths grows.",
}

rows, prow, codes = [], [], []
MUTDIR = config.out("3_tjs", "mut3")  # mutant .puml (and .png) files
for b in base:
    kind = pool.pop(); note = ""
    lines, acts, A, decs, Dn, P, S = sites(b)
    if not S[kind]:
        old = kind
        elig = [k for k in TYPES if S[k]]
        left = Counter(pool)                      # remaining quota per type
        top = max(left[k] for k in elig) if any(left[k] for k in elig) else 0
        kind = rng.choice([k for k in elig if left[k] == top])
        if left[kind]:
            pool.remove(kind); pool.append(old)    # swap quotas so the totals stay balanced
        note = f"Drawn change '{NAMES[old]}' had no eligible site; redrawn as '{NAMES[kind]}'."
    mcode, eg, desc = edit(b, kind, lines, acts, A, decs, Dn, S)
    mid = b["id"] + "-M3"
    Pexp = mut3.type_paths(eg)
    mg, mleft = mut2.graph_of(mcode)
    Pobs = mut3.type_paths(mg)
    nconc0, nconc1 = len(mut3.id_paths(b["g"])), len(mut3.id_paths(mg))
    I, U = P & Pexp, P | Pexp; Io, Uo = P & Pobs, P | Pobs
    Pc, Pexpc, Pobsc = {mut3.collapse(p) for p in P}, {mut3.collapse(p) for p in Pexp}, {mut3.collapse(p) for p in Pobs}
    beh0, beh1 = mut2.behaviour(b["g"]), mut2.behaviour(mg, mleft)
    a1 = dmc.analyse_diagram(mcode); gg, gerr, _, _ = gedmod.parse_diagram(mcode)
    p = MUTDIR / f"{mid}.puml"; p.write_text(mcode, encoding="utf-8")
    renders = config.render(p)
    chk = {"observed path set = expected": Pobs == Pexp, "TJS as expected": abs(mut3.tjs(P, Pobs) - mut3.tjs(P, Pexp)) < 1e-12,
           "collapsed path set = expected": Pobsc == Pexpc,
           "reachability & soundness kept": beh1 == beh0 == dict(unreachable=0, no_final=0, sound=True),
           "renders in PlantUML": renders, "DMC script: consistent": bool(a1["dmc_consistent"]), "GED script parses": gg is not None}
    if kind in ("LABELS", "ADD_DUP"):
        chk["TJS = 1"] = mut3.tjs(P, Pobs) == 1.0
    if kind == "ADD_NEW":
        chk["all original sequences kept, ≥1 new"] = P <= Pobs and bool(Pobs - P)
    if kind == "REMOVE_UNIQUE":
        chk["unique sequences removed"] = not (S["REMOVE_UNIQUE"] and False) and bool(P - Pobs)
    allok = all(v for v in chk.values() if v is not None)  # None = rendering not checked
    f4 = lambda x: f"{x:.4f}"
    exp_vals = (f"|P| = {len(P)}; |P'| = {len(Pexp)}; |P ∩ P'| = {len(I)}; |P ∪ P'| = {len(U)}; TJS = {len(I)}/{len(U)} = {f4(mut3.tjs(P, Pexp))}; "
                f"removed {len(P - Pexp)}, added {len(Pexp - P)}. Collapsed-run variant: TJS = {f4(mut3.tjs(Pc, Pexpc))}")
    obs_vals = (f"|P| = {len(P)}; |P'| = {len(Pobs)}; |P ∩ P'| = {len(Io)}; |P ∪ P'| = {len(Uo)}; TJS = {len(Io)}/{len(Uo)} = {f4(mut3.tjs(P, Pobs))}; "
                f"removed {len(P - Pobs)}, added {len(Pobs - P)}; concrete paths {nconc0}→{nconc1}. Collapsed-run variant: TJS = {f4(mut3.tjs(Pc, Pobsc))}")
    rows.append([mid, b["id"], b["num"], b["model"], NAMES[kind], desc, note, EXP_TXT[kind], exp_vals, obs_vals,
                 "; ".join(f"{k}: {config.yn(v, 'yes', 'NO')}" for k, v in chk.items()), "Yes" if allok else "NO",
                 len(P), len(Pexp), len(I), len(U), round(mut3.tjs(P, Pexp), 4), len(Pobs), len(Io), len(Uo), round(mut3.tjs(P, Pobs), 4),
                 round(mut3.tjs(Pc, Pexpc), 4), round(mut3.tjs(Pc, Pobsc), 4)])
    for p_ in sorted(U | Uo, key=lambda x: (len(x), x)):
        prow.append([mid, NAMES[kind], mut3.fmt(p_), "Yes" if p_ in P else "", "Yes" if p_ in Pexp else "", "Yes" if p_ in Pobs else "",
                     "kept" if (p_ in P and p_ in Pexp) else ("removed" if p_ in P else "added")])
    codes.append([mid, b["id"], NAMES[kind], b["code"], mcode])

json.dump(dict(rows=rows), open(config.out("3_tjs", "mut3_rows.json"), "w"))
print(Counter(r[4] for r in rows)); print("all match:", sum(r[11] == "Yes" for r in rows), "/", len(rows))
for r in rows:
    if r[11] != "Yes":
        print(r[0], r[4], r[10], "\n  ", r[8], "\n  ", r[9])
    if r[6]:
        print("REDRAW", r[0], r[6])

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
 ["Scope", f"A fresh round: one randomly chosen change per baseline of the 20-story sample (100 baselines; S095-GRK represented by S095-GRK-R1). Seed {mut3.SEED}; types from a shuffled pool (20 each), redrawn only when a baseline had no eligible site."],
 ["Node-type path", "An edge-simple path (no edge used twice, so each loop body is traversed at most once) from the Start node to a Final node (or an open end), written as the sequence of node types: Start, Action, Decision, Merge, Fork, Join, Final. P = set of distinct node-type paths of the baseline, P' = of the mutant. A 'concrete path' is the node sequence itself."],
 ["TJS", "Type Jaccard similarity = |P ∩ P'| / |P ∪ P'| on node-type path sets. A secondary variant collapses runs of the same type (Action×3 → Action) before comparing."],
 ["Expected response", "Derived before parsing the mutant: the known edit was applied to the baseline graph (by node ID), the expected path set P' was enumerated from that edited graph, and |P ∩ P'|, |P ∪ P'| and TJS were computed. Observed: the mutant PlantUML was parsed and its path set enumerated; it must equal the expected set exactly."],
 ["Change details", f"Trunk insertion: ':{mut3.INS};' after an action that lies on every start-to-final path. New branch / duplicate branch: an if…else…endif (no elseif, no stop/break inside, with a merge) is rewritten as an equivalent switch with the same two cases, and a third case is added. Both earlier scripts model elseif as an extra chained decision, which would also change the existing else-paths; a switch case is the PlantUML construct that adds a pure alternative. The new branch contains a nested decision (a node-type sequence absent from the baseline); the duplicate branch repeats the node types of an existing simple branch with new labels. Branch removal: the else-branch (a simple action chain) of such an if is deleted, leaving an empty false path; only branches producing at least one node-type sequence found on no other path were eligible. Labels: one action and one condition get clearly different text."],
 ["Other checks", "Mutants render in PlantUML, parse with the uploaded GED script, are DMC-consistent under the uploaded DMC script, and keep reachability and Petri-net soundness."],
]
sheet("README", ["Item", "Detail"], readme, [22, 140], first=True)
summ = [[NAMES[k], sum(r[4] == NAMES[k] for r in rows), sum(r[4] == NAMES[k] and r[11] == "Yes" for r in rows),
         min((r[16] for r in rows if r[4] == NAMES[k]), default=None), max((r[16] for r in rows if r[4] == NAMES[k]), default=None)] for k in TYPES]
summ.append(["All", len(rows), sum(r[11] == "Yes" for r in rows), "", ""])
sheet("Summary", ["Change", "Mutants", "Expected response confirmed", "Expected TJS (min)", "Expected TJS (max)"], summ, [70, 9, 14, 12, 12])
sheet("Mutants", ["Mutant", "Baseline", "Story #", "Model", "Change", "Exact edit", "Assignment note", "Expected response", "Expected values",
                  "Observed values", "Checks", "Expected response confirmed", "|P|", "Expected |P'|", "Expected |∩|", "Expected |∪|", "Expected TJS",
                  "Observed |P'|", "Observed |∩|", "Observed |∪|", "Observed TJS", "Expected TJS (collapsed)", "Observed TJS (collapsed)"],
      rows, [15, 13, 7, 9, 30, 52, 20, 44, 50, 50, 46, 10] + [7] * 11, flag=(12,))
sheet("Path sets", ["Mutant", "Change", "Node-type path", "In baseline P", "In expected P'", "In observed P'", "Status"], prow, [15, 30, 100, 9, 9, 9, 9])
sheet("PlantUML code", ["Mutant", "Baseline", "Change", "Baseline PlantUML", "Mutant PlantUML"], codes, [15, 13, 30, 60, 60])
wb.save(config.out("3_tjs", "Mutants_Round3_20Stories.xlsx")); print("saved")
