"""Round 4 (RAC): action replacement, restoration, equivalent expression, unrelated action, duplicate,
verb kept/object replaced (seed 271828). Writes results/4_rac/Mutants_Round4_RAC_20Stories.xlsx.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json, random, os, subprocess, sys
from collections import Counter
import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter
import core, mut2, mut4
from mut4 import NAMES, TYPES, R, COV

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
rng = random.Random(mut4.SEED)
pool = TYPES * 17; rng.shuffle(pool)


def ind(line):
    return line[:len(line) - len(line.lstrip())]


def sites(b):
    g, lines = b["g"], b["code"].split("\n")
    acts = mut2.action_lines(lines); A = [n for n in g["nodes"] if n["type"] == "Action"]
    kof = {n["id"]: k for k, n in enumerate(A)}
    outs = Counter(e["src"] for e in g["edges"]); ins = Counter(e["dst"] for e in g["edges"])
    succ = {e["src"]: e for e in g["edges"]}; pred = {e["dst"]: e for e in g["edges"]}
    pairs = {(e["src"], e["dst"]) for e in g["edges"]}
    car = mut4.carriers(b["id"], b["num"], g)

    def seq_ok(k):      # action followed (in text) by an action or stop, single unguarded out-edge
        a, e_, back = acts[k]
        if back or outs[A[k]["id"]] != 1 or succ[A[k]["id"]]["guard"]:
            return False
        nxt = next((l.strip().lower() for l in lines[e_ + 1:] if l.strip()), "")
        return nxt.startswith(":") or nxt in ("stop", "end")
    S = {k: [] for k in TYPES}
    for rid, nodes in car.items():
        for nid in nodes:
            k = kof[nid]
            if acts[k][2]:
                continue
            lab = A[k]["label"]
            if len(nodes) == 1:
                S["REPLACE_ONLY"].append((rid, k))
                if ins[nid] == 1 and outs[nid] == 1 and (pred[nid]["src"], succ[nid]["dst"]) not in pairs:
                    S["RESTORE"].append((rid, k))
            if mut4.equivalent(lab):
                S["EQUIV"].append((rid, k))
            if seq_ok(k):
                S["DUPLICATE"].append((rid, k))
            if mut4.verb_object(lab, "x"):
                S["VERB_OBJECT"].append((rid, k))
    S["ADD_UNRELATED"] = [k for k in range(len(acts)) if seq_ok(k)]
    return lines, acts, A, car, S


EXP_TXT = {
 "REPLACE_ONLY": "The requirement loses its only matching action: it becomes uncovered and RAC drops by one required action.",
 "RESTORE": "The incomplete version lacks the required action (RAC one lower); restoring it returns RAC to the baseline value, and the restored diagram equals the baseline.",
 "EQUIV": "RAC remains unchanged: the equivalent wording still expresses the requirement.",
 "ADD_UNRELATED": "RAC remains unchanged: the new action matches no requirement, covered or uncovered.",
 "DUPLICATE": "RAC remains unchanged: a duplicate adds no new coverage and is not double-counted.",
 "VERB_OBJECT": "The altered action should lose its match; RAC drops by one if no other action covers the requirement, otherwise RAC is unchanged.",
}

rows, codes = [], []
MUTDIR = config.out("4_rac", "mut4")  # mutant .puml (and .png) files
for b in base:
    kind = pool.pop(); note = ""
    lines, acts, A, car, S = sites(b)
    if not S[kind]:
        old = kind; elig = [k for k in TYPES if S[k]]; left = Counter(pool)
        top = max(left[k] for k in elig) if any(left[k] for k in elig) else 0
        kind = rng.choice([k for k in elig if left[k] == top])
        if left[kind]:
            pool.remove(kind); pool.append(old)
        note = f"Drawn change '{NAMES[old]}' had no eligible site (targets must be covered in the baseline); redrawn as '{NAMES[kind]}'."
    status = {rid: COV[(b["id"], rid)][0] for rid, *_ in mut4.req_actions(b["num"])}
    c, k_ = mut4.rac(b["id"], b["num"], status)
    L = list(lines); inc_code = None; target_rid = None; removed, added = [], []
    if kind in ("REPLACE_ONLY", "EQUIV", "VERB_OBJECT"):
        rid, k = rng.choice(S[kind]); target_rid = rid
        a, e_, _ = acts[k]; old = A[k]["label"]
        if kind == "REPLACE_ONLY":
            new = next(t for t in rng.sample(mut4.UNRELATED_ACTIONS, len(mut4.UNRELATED_ACTIONS)) if mut4.unrelated_to_story(t, b["num"]))
        elif kind == "EQUIV":
            new = mut4.equivalent(old)
        else:
            obj = next(t for t in rng.sample(mut4.UNRELATED_OBJECTS, len(mut4.UNRELATED_OBJECTS)) if mut4.unrelated_to_story(t, b["num"]))
            new = mut4.verb_object(old, obj)
        L = L[:a] + [f"{ind(L[a])}:{new};"] + L[e_ + 1:]
        removed, added = [old], [new]
        others = [n for n in car[rid] if n != A[k]["id"]]
        if kind == "REPLACE_ONLY":
            exp_status = "Missing"
        elif kind == "EQUIV":
            exp_status = "Covered"
        else:
            exp_status = "Missing" if not others else "Covered"
        exp_c = c - (1 if exp_status == "Missing" else 0)
        desc = (f"{'Replaced' if kind != 'EQUIV' else 'Reworded'} action {b['id']}.{A[k]['id']} '{old}' → '{new}' "
                f"(line {a + 1}); it is {'the only' if not others else 'one of ' + str(len(car[rid]))} action(s) covering {rid} "
                f"('{next(x[2] for x in R[b['num']]['items'] if x[0] == rid)}').")
    elif kind == "RESTORE":
        rid, k = rng.choice(S[kind]); target_rid = rid; a, e_, _ = acts[k]
        inc = L[:a] + L[e_ + 1:]; inc_code = "\n".join(inc)
        exp_c = c; exp_status = "Covered"
        desc = (f"Incomplete version: removed {b['id']}.{A[k]['id']} '{A[k]['label']}' (lines {a + 1}-{e_ + 1}), the only action covering {rid}; "
                f"its predecessor now connects to its successor. Restored version: the same action re-inserted at the same place.")
    elif kind == "ADD_UNRELATED":
        k = rng.choice(S[kind]); a, e_, _ = acts[k]
        new = next(t for t in rng.sample(mut4.UNRELATED_ACTIONS, len(mut4.UNRELATED_ACTIONS)) if mut4.unrelated_to_story(t, b["num"]))
        L = L[:e_ + 1] + [f"{ind(L[a])}:{new};"] + L[e_ + 1:]; added = [new]; exp_c = c; exp_status = None
        unc = [x[0] for x in mut4.req_actions(b["num"]) if status[x[0]] != "Covered"]
        desc = (f"Inserted unrelated action '{new}' after {b['id']}.{A[k]['id']} '{A[k]['label']}' (line {e_ + 1}). "
                f"It shares no content word with any requirement of the story" + (f", including the uncovered {', '.join(unc)}." if unc else "."))
    else:  # DUPLICATE
        rid, k = rng.choice(S[kind]); target_rid = rid; a, e_, _ = acts[k]
        L = L[:e_ + 1] + [f"{ind(L[a])}:{A[k]['label']};"] + L[e_ + 1:]; added = [A[k]["label"]]; exp_c = c; exp_status = "Covered"
        desc = f"Duplicated covered action {b['id']}.{A[k]['id']} '{A[k]['label']}' ({rid}) directly after itself (line {e_ + 1})."
    mcode = "\n".join(L) if kind != "RESTORE" else b["code"]
    mid = b["id"] + "-M4"
    # ---- structure of mutant (and incomplete version)
    mg, mleft = mut2.graph_of(mcode)
    dN, dE = len(mg["nodes"]) - len(b["g"]["nodes"]), len(mg["edges"]) - len(b["g"]["edges"])
    expN = {"REPLACE_ONLY": 0, "EQUIV": 0, "VERB_OBJECT": 0, "ADD_UNRELATED": 1, "DUPLICATE": 1, "RESTORE": 0}[kind]
    lab0 = Counter(n["label"] for n in b["g"]["nodes"] if n["type"] == "Action"); lab1 = Counter(n["label"] for n in mg["nodes"] if n["type"] == "Action")
    obs_removed, obs_added = sorted((lab0 - lab1).elements()), sorted((lab1 - lab0).elements())
    chk = {"node/edge change as specified": dN == expN and dE == expN,
           "only the intended labels changed": obs_removed == sorted(removed) and obs_added == sorted(added)}
    inc_info = ""
    if kind == "RESTORE":
        ig, ileft = mut2.graph_of(inc_code)
        il = Counter(n["label"] for n in ig["nodes"] if n["type"] == "Action")
        chk["incomplete version lacks exactly that action"] = sorted((lab0 - il).elements()) == [A[k]["label"]] and \
            len(ig["nodes"]) == len(b["g"]["nodes"]) - 1 and len(ig["edges"]) == len(b["g"]["edges"]) - 1
        chk["incomplete version: no other action carries the requirement"] = not any(n["type"] == "Action" and n["label"] in COV[(b["id"], target_rid)][1] for n in ig["nodes"])
        chk["restored version identical to baseline"] = mcode == b["code"]
        bi = mut2.behaviour(ig, ileft)
        chk["incomplete version: reachability & soundness"] = bi == dict(unreachable=0, no_final=0, sound=True)
        inc_info = f"incomplete version: RAC {c - 1}/{k_} = {(c - 1) / k_:.3f}"
    if kind in ("REPLACE_ONLY", "VERB_OBJECT", "EQUIV", "DUPLICATE"):
        others_after = [n for n in mg["nodes"] if n["type"] == "Action" and n["label"] in COV[(b["id"], target_rid)][1]]
        if kind == "REPLACE_ONLY":
            chk["no other action carries the requirement"] = not others_after
        if kind == "VERB_OBJECT":
            chk["remaining carriers as predicted"] = (len(others_after) == 0) == (exp_status == "Missing")
            vs0, vs1 = mut4.verb_split(removed[0]), mut4.verb_split(added[0])
            chk["verb kept, object replaced"] = vs0[0] == vs1[0] and vs0[1] != vs1[1]
        if kind == "DUPLICATE":
            chk["carrier count +1"] = len(others_after) == len(car[target_rid]) + 1
    if kind in ("REPLACE_ONLY", "ADD_UNRELATED", "VERB_OBJECT"):
        chk["new text unrelated to every requirement"] = all(mut4.unrelated_to_story(
            t if kind != "VERB_OBJECT" else mut4.verb_split(t)[1], b["num"]) for t in added)
    beh = mut2.behaviour(mg, mleft); a1 = dmc.analyse_diagram(mcode); gg = gedmod.parse_diagram(mcode)[0]
    chk["reachability & soundness kept"] = beh == dict(unreachable=0, no_final=0, sound=True)
    chk["DMC-consistent; GED script parses"] = bool(a1["dmc_consistent"]) and gg is not None
    for nm, code in ([(mid, mcode)] + ([(mid + "-incomplete", inc_code)] if inc_code else [])):
        p = MUTDIR / f"{nm}.puml"; p.write_text(code, encoding="utf-8")
        chk[f"renders ({'incomplete' if nm.endswith('incomplete') else 'mutant'})"] = config.render(p)
    allok = all(v for v in chk.values() if v is not None)  # None = rendering not checked
    reqtxt = next((x[2] for x in R[b["num"]]["items"] if x[0] == target_rid), "") if target_rid else ""
    lex = ""
    if added:
        lex = "; ".join(f"'{t}': token distance to requirement {target_rid or 'texts'} = "
                        + (f"{mut4.token_distance(t, reqtxt):.2f}" if reqtxt else
                           f"{min(mut4.token_distance(t, x[2]) for x in R[b['num']]['items']):.2f} (closest)") for t in added)
        if removed:
            lex += f"; original '{removed[0]}' = {mut4.token_distance(removed[0], reqtxt):.2f}"
    stat_line = ", ".join(f"{x[0]} {status[x[0]]}" for x in mut4.req_actions(b["num"]))
    exp_vals = (f"Baseline RAC {c}/{k_} = {c / k_:.3f} ({stat_line}). "
                + (f"Incomplete RAC {c - 1}/{k_} = {(c - 1) / k_:.3f} → restored RAC {exp_c}/{k_} = {exp_c / k_:.3f} (+1 required action). " if kind == "RESTORE" else
                   f"Expected RAC {exp_c}/{k_} = {exp_c / k_:.3f} (Δ = {exp_c - c:+d}); " + (f"{target_rid} → {exp_status}. " if target_rid else "no requirement affected. "))
                + f"Structure: actions {expN:+d}, nodes {expN:+d}, edges {expN:+d}" + ("" if kind != "RESTORE" else " (restored vs baseline); incomplete: −1 node, −1 edge"))
    rows.append([mid, b["id"], b["num"], b["model"], NAMES[kind], desc, note, EXP_TXT[kind], exp_vals, target_rid or "—", reqtxt,
                 c, k_, round(c / k_, 4), (c - 1) if kind == "RESTORE" else None, exp_c, round(exp_c / k_, 4), exp_c - c,
                 "; ".join(f"{k}: {config.yn(v, 'yes', 'NO')}" for k, v in chk.items()), lex, "Yes" if allok else "NO"])
    codes.append([mid, b["id"], NAMES[kind], b["code"], inc_code or "—", mcode])

json.dump(dict(rows=rows), open(config.out("4_rac", "mut4_rows.json"), "w"))
print(Counter(r[4] for r in rows)); print("all realised:", sum(r[-1] == "Yes" for r in rows), "/", len(rows))
for r in rows:
    if r[-1] != "Yes":
        print("FAIL", r[0], r[4], r[18])
print("redraws:", sum(1 for r in rows if r[6]))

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
 ["Scope", f"A fresh round: one randomly chosen change per baseline of the 20-story sample (100 baselines; S095-GRK represented by S095-GRK-R1). Seed {mut4.SEED}; types from a shuffled pool (17 each), redrawn only when a baseline had no eligible site, preferring the type with most remaining quota."],
 ["RAC", "Required-action coverage = covered required actions / required actions of the story (Requirements sheet of Diagram_Baselines.xlsx). Baseline statuses come from the reviewed coverage (Coverage sheet): Covered counts; Ambiguous and Missing count as not covered. Required conditions are not part of RAC."],
 ["Baseline rule", "Changes that act on a requirement (replace the only action, restore, equivalent, duplicate, verb–object) only target requirements that are Covered in the baseline. 'Only action' means exactly one action node carries the requirement."],
 ["Change details", "Unrelated actions/objects are taken from a fixed list and must share no content word (stemmed, stop words removed, as in the GED script) with any requirement of the story. Equivalent expressions replace only the verb with an unambiguous synonym, keeping the object (e.g. 'Send notification to player' → 'Dispatch notification to player'). Verb–object keeps the subject and verb and replaces the object. Duplicates are inserted directly after the original. Restore: the incomplete version removes the requirement's only action (predecessor reconnected to successor); the restored version re-inserts it, giving back the baseline text."],
 ["Expected response", "Stated per change and quantified as baseline RAC → expected RAC (with Δ and the requirement whose status changes), plus the expected structural change."],
 ["Checks", "Each mutant is parsed: node/edge change and the exact set of changed action labels must match the specification; targets must have the predicted remaining carriers; unrelated text must match no requirement; mutants (and incomplete versions) render, stay DMC-consistent, parse with the GED script, and keep reachability and soundness. These checks confirm the edits and their coverage preconditions; whether an automatic RAC matcher reproduces the expected values is the next test."],
 ["Lexical note", "Token distance (GED script's measure; 0 = same content words, 1 = none shared) between the new label and the target requirement is listed: equivalent expressions can be lexically distant (a purely lexical matcher may miss them), and verb–object changes keep the verb (a verb-only matcher may wrongly keep the match)."],
]
sheet("README", ["Item", "Detail"], readme, [22, 140], first=True)
summ = [[NAMES[k], sum(r[4] == NAMES[k] for r in rows), sum(r[4] == NAMES[k] and r[-1] == "Yes" for r in rows),
         sum(r[4] == NAMES[k] and r[17] < 0 for r in rows), sum(r[4] == NAMES[k] and r[17] == 0 for r in rows)] for k in TYPES]
summ.append(["All", len(rows), sum(r[-1] == "Yes" for r in rows), sum(r[17] < 0 for r in rows), sum(r[17] == 0 for r in rows)])
sheet("Summary", ["Change", "Mutants", "Edit realised as specified", "Expected RAC lower", "Expected RAC unchanged"], summ, [70, 9, 12, 10, 10])
sheet("Mutants", ["Mutant", "Baseline", "Story #", "Model", "Change", "Exact edit", "Assignment note", "Expected response", "Expected values",
                  "Target requirement", "Requirement text", "Baseline covered", "Required actions", "Baseline RAC", "Incomplete covered (restore)",
                  "Expected covered", "Expected RAC", "Expected Δ covered", "Checks", "Lexical distance (information)", "Edit realised as specified"],
      rows, [15, 13, 7, 9, 30, 52, 22, 42, 52, 8, 34, 8, 8, 8, 9, 8, 8, 8, 50, 40, 10], flag=(21,))
sheet("PlantUML code", ["Mutant", "Baseline", "Change", "Baseline PlantUML", "Incomplete version (restore only)", "Mutant PlantUML"], codes, [15, 13, 30, 55, 55, 55])
wb.save(config.out("4_rac", "Mutants_Round4_RAC_20Stories.xlsx")); print("saved")
