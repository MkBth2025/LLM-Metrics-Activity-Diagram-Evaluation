"""Round 5 (CCov): decision-label replacement, restoration, equivalent expression, unrelated decision, duplicate,
reversed negation, changed threshold/Boolean (seed 161803). Writes results/5_ccov/Mutants_Round5_Conditions_20Stories.xlsx.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json, random, os, subprocess, sys
from collections import Counter
import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter
import core, mut2, mut5
from mut5 import NAMES, TYPES, R, COV, V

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
rng = random.Random(mut5.SEED)
pool = TYPES * 8; rng.shuffle(pool)


def ind(line):
    return line[:len(line) - len(line.lstrip())]


def sites(b):
    g, lines = b["g"], b["code"].split("\n")
    acts = mut2.action_lines(lines); A = [n for n in g["nodes"] if n["type"] == "Action"]
    decs = mut2.decision_lines(lines); Dn = [n for n in g["nodes"] if n["type"] == "Decision"]
    dk = {n["id"]: k for k, n in enumerate(Dn)}
    outs = Counter(e["src"] for e in g["edges"]); succ = {e["src"]: e for e in g["edges"]}
    car = mut5.carriers(b["id"], b["num"], g)
    seq = []
    for k, (a, e_, back) in enumerate(acts):
        if back or outs[A[k]["id"]] != 1 or succ[A[k]["id"]]["guard"]:
            continue
        nxt = next((l.strip().lower() for l in lines[e_ + 1:] if l.strip()), "")
        if nxt.startswith(":") or nxt in ("stop", "end"):
            seq.append(k)
    S = {t: [] for t in TYPES}
    for rid, nodes in car.items():
        decn = [nid for nid, t in nodes if t == "Decision"]
        for nid in decn:
            lab = Dn[dk[nid]]["label"]
            if lab not in V:
                continue
            if len(nodes) == 1:
                S["REPLACE_DEC"].append((rid, nid)); S["RESTORE_COND"].append((rid, nid))
            S["EQUIV_COND"].append((rid, nid)); S["NEGATE"].append((rid, nid)); S["THRESHOLD_BOOL"].append((rid, nid))
            if seq:
                S["DUPLICATE_COND"].append((rid, nid))
    S["ADD_UNRELATED_DEC"] = [None] if seq else []
    return lines, acts, A, decs, Dn, dk, car, seq, S


EXP_TXT = {
 "REPLACE_DEC": "The condition loses its only matching decision: it becomes uncovered and required-condition coverage drops.",
 "RESTORE_COND": "The incomplete version (condition label replaced) lacks the condition; restoring the label returns coverage to the baseline, and the restored diagram equals the baseline.",
 "EQUIV_COND": "Coverage remains unchanged: the equivalent wording still expresses the required condition.",
 "ADD_UNRELATED_DEC": "Coverage remains unchanged: the new decision matches no required condition, covered or missing (for stories without required conditions, condition coverage stays undefined).",
 "DUPLICATE_COND": "Coverage remains unchanged: a repeated condition adds no coverage and is not double-counted.",
 "NEGATE": "The reversed condition no longer expresses the requirement: it should lose its match, so coverage drops unless another node still covers the condition.",
 "THRESHOLD_BOOL": "The changed relation or Boolean form no longer expresses the requirement: it should lose its match, so coverage drops unless another node still covers the condition.",
}

rows, codes = [], []
MUTDIR = config.out("5_ccov", "mut5")  # mutant .puml (and .png) files
for b in base:
    conds = mut5.req_conds(b["num"])
    lines, acts, A, decs, Dn, dk, car, seq, S = sites(b)
    note = ""
    if not conds:
        kind = "ADD_UNRELATED_DEC"; note = "Story has no required condition: only an unrelated decision can be added."
    else:
        kind = pool.pop()
        if not S[kind]:
            old = kind; elig = [k for k in TYPES if S[k]]; left = Counter(pool)
            top = max(left[k] for k in elig) if any(left[k] for k in elig) else 0
            kind = rng.choice([k for k in elig if left[k] == top])
            if left[kind]:
                pool.remove(kind); pool.append(old)
            note = f"Drawn change '{NAMES[old]}' had no eligible site (targets must be Covered; 'only decision' needs a single decision carrier); redrawn as '{NAMES[kind]}'."
    status = {rid: COV[(b["id"], rid)][0] for rid, *_ in conds}
    c, k_ = sum(v == "Covered" for v in status.values()), len(conds)
    L = list(lines); inc_code = None; target = None; removed, added = [], []; addN = 0
    if kind in ("REPLACE_DEC", "RESTORE_COND", "EQUIV_COND", "NEGATE", "THRESHOLD_BOOL"):
        rid, nid = rng.choice(S[kind]); target = rid; kd = dk[nid]; old = Dn[kd]["label"]; ln = decs[kd]
        how = ""
        if kind in ("REPLACE_DEC", "RESTORE_COND"):
            new = next(t for t in rng.sample(mut5.UNRELATED_CONDS, 3) if mut5.unrelated_to_story(t, b["num"]))
        elif kind == "EQUIV_COND":
            new = V[old][0]
        elif kind == "NEGATE":
            new = V[old][1]
        else:
            new, how = mut5.threshold_bool(old)
        rc = mut2.raw_cond(L[ln]); newline = L[ln].replace(f"({rc})", f"({new})", 1); assert newline != L[ln]
        L[ln] = newline
        others = [x for x in car[rid] if x[0] != nid]
        if kind == "RESTORE_COND":
            inc_code = "\n".join(L); L = list(lines); exp_c = c; exp_st = "Covered"
            desc = (f"Incomplete version: decision {b['id']}.{nid} '{old}' (line {ln + 1}), the only node covering {rid}, relabelled '{new}'. "
                    f"Restored version: the original label '{old}' put back.")
        else:
            removed, added = [old], [new]
            exp_st = "Covered" if (kind == "EQUIV_COND" or others) else "Missing"
            exp_c = c - (exp_st == "Missing")
            verb = {"REPLACE_DEC": "Replaced", "EQUIV_COND": "Rewrote", "NEGATE": "Reversed the negation of", "THRESHOLD_BOOL": "Changed"}[kind]
            desc = (f"{verb} decision {b['id']}.{nid} '{old}' → '{new}' (line {ln + 1})" + (f" — {how}" if how else "") +
                    f"; it is {'the only node' if not others else 'one of ' + str(len(car[rid])) + ' nodes'} covering {rid} "
                    f"('{next(x[2] for x in conds if x[0] == rid)}').")
    else:
        k = rng.choice(seq); a, e_, _ = acts[k]; i0 = ind(L[a])
        if kind == "ADD_UNRELATED_DEC":
            lab = next(t for t in rng.sample(mut5.UNRELATED_CONDS, 3) if mut5.unrelated_to_story(t, b["num"])); act = mut5.UNRELATED_ACT
            exp_c = c; exp_st = None
        else:
            rid, nid = rng.choice(S[kind]); target = rid; lab = Dn[dk[nid]]["label"]; act = mut5.DUP_ACT; exp_c = c; exp_st = "Covered"
        block = [f"{i0}if ({lab}) then (yes)", f"{i0}  :{act};", f"{i0}else (no)", f"{i0}endif"]
        L = L[:e_ + 1] + block + L[e_ + 1:]; added = [lab]; addN = 3
        miss = [x[0] for x in conds if status[x[0]] != "Covered"]
        desc = (f"Inserted 'if ({lab}) then (yes) :{act}; else (no) endif' after {b['id']}.{A[k]['id']} '{A[k]['label']}' (line {e_ + 1})"
                + (f"; it repeats the matched condition {target}." if kind == "DUPLICATE_COND" else
                   ("; it shares no content word with any requirement" + (f", including the missing {', '.join(miss)}" if miss else "") + ".")))
    mcode = "\n".join(L)
    mid = b["id"] + "-M5"
    mg, mleft = mut2.graph_of(mcode)
    dN, dE = len(mg["nodes"]) - len(b["g"]["nodes"]), len(mg["edges"]) - len(b["g"]["edges"])
    cnt = lambda gg, t: sum(n["type"] == t for n in gg["nodes"])
    d0 = Counter(n["label"] for n in b["g"]["nodes"] if n["type"] == "Decision"); d1 = Counter(n["label"] for n in mg["nodes"] if n["type"] == "Decision")
    chk = {"structure change as specified": (dN, dE) == ((addN, 4) if addN else (0, 0)) and cnt(mg, "Decision") - cnt(b["g"], "Decision") == (1 if addN else 0)
                                            and cnt(mg, "Merge") - cnt(b["g"], "Merge") == (1 if addN else 0),
           "only the intended decision labels changed": sorted((d0 - d1).elements()) == sorted(removed) and sorted((d1 - d0).elements()) == sorted(added)}
    if kind == "RESTORE_COND":
        ig, ileft = mut2.graph_of(inc_code)
        chk["incomplete version: no node carries the condition"] = not any(n["label"] in COV[(b["id"], target)][1] for n in ig["nodes"])
        chk["restored version identical to baseline"] = mcode == b["code"]
        chk["incomplete version: reachability & soundness"] = mut2.behaviour(ig, ileft) == dict(unreachable=0, no_final=0, sound=True)
    if kind in ("REPLACE_DEC", "NEGATE", "THRESHOLD_BOOL"):
        left_after = [n for n in mg["nodes"] if n["label"] in COV[(b["id"], target)][1]]
        chk["remaining carriers as predicted"] = (len(left_after) == 0) == (exp_st == "Missing")
    if kind == "DUPLICATE_COND":
        chk["condition now carried twice as often"] = sum(n["label"] in COV[(b["id"], target)][1] and n["type"] == "Decision" for n in mg["nodes"]) == \
            sum(n["label"] in COV[(b["id"], target)][1] and n["type"] == "Decision" for n in b["g"]["nodes"]) + 1
    if kind in ("REPLACE_DEC", "ADD_UNRELATED_DEC"):
        chk["new condition unrelated to every requirement"] = all(mut5.unrelated_to_story(t, b["num"]) for t in added)
    beh = mut2.behaviour(mg, mleft); a1 = dmc.analyse_diagram(mcode); gg = gedmod.parse_diagram(mcode)[0]
    chk["reachability & soundness kept"] = beh == dict(unreachable=0, no_final=0, sound=True)
    chk["DMC-consistent; GED script parses"] = bool(a1["dmc_consistent"]) and gg is not None
    for nm, code in ([(mid, mcode)] + ([(mid + "-incomplete", inc_code)] if inc_code else [])):
        p = MUTDIR / f"{nm}.puml"; p.write_text(code, encoding="utf-8")
        chk[f"renders ({'incomplete' if nm.endswith('incomplete') else 'mutant'})"] = config.render(p)
    allok = all(v for v in chk.values() if v is not None)  # None = rendering not checked
    ctext = next((x[2] for x in conds if x[0] == target), "") if target else (conds[0][2] if conds else "")
    lex = ""
    if added and conds:
        lex = "; ".join(f"'{t}': token distance to condition = {mut5.token_distance(t, ctext):.2f}" for t in added)
        if removed:
            lex += f"; original '{removed[0]}' = {mut5.token_distance(removed[0], ctext):.2f}"
    if k_:
        exp_vals = (f"Baseline condition coverage {c}/{k_} = {c / k_:.3f} ({', '.join(f'{r} {s}' for r, s in status.items())}). "
                    + (f"Incomplete {c - 1}/{k_} = {(c - 1) / k_:.3f} → restored {c}/{k_} = {c / k_:.3f} (coverage returns to the baseline). " if kind == "RESTORE_COND" else
                       f"Expected {exp_c}/{k_} = {exp_c / k_:.3f} (Δ = {exp_c - c:+d})" + (f"; {target} → {exp_st}. " if target else "; no condition affected. ")))
    else:
        exp_vals = "No required condition: coverage undefined before and after; the new decision is not a required condition. "
    exp_vals += f"Structure: decisions {'+1' if addN else '±0'}, merges {'+1' if addN else '±0'}, actions {'+1' if addN else '±0'}, nodes {'+3' if addN else '±0'}, edges {'+4' if addN else '±0'}."
    rows.append([mid, b["id"], b["num"], b["model"], NAMES[kind], desc, note, EXP_TXT[kind], exp_vals, target or "—", ctext or "—",
                 c if k_ else None, k_, round(c / k_, 4) if k_ else None, (c - 1) if kind == "RESTORE_COND" else None,
                 exp_c if k_ else None, round(exp_c / k_, 4) if k_ else None, (exp_c - c) if k_ else None,
                 "; ".join(f"{k}: {config.yn(v, 'yes', 'NO')}" for k, v in chk.items()), lex, "Yes" if allok else "NO"])
    codes.append([mid, b["id"], NAMES[kind], b["code"], inc_code or "—", mcode])

json.dump(dict(rows=rows), open(config.out("5_ccov", "mut5_rows.json"), "w"))
print(Counter(r[4] for r in rows)); print("realised:", sum(r[-1] == "Yes" for r in rows), "/", len(rows))
cond_rows = [r for r in rows if r[12]]
print("condition stories:", Counter(r[4] for r in cond_rows))
for r in rows:
    if r[-1] != "Yes":
        print("FAIL", r[0], r[4], r[18])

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
 ["Scope", f"A fresh round: one change per baseline of the 20-story sample (100 baselines; S095-GRK represented by S095-GRK-R1). Seed {mut5.SEED}. The 50 diagrams of the 10 stories with a required condition receive one of the seven changes from a shuffled, balanced pool (redrawn only when ineligible, preferring the type with most remaining quota). The 50 diagrams of the 10 stories without a required condition can only receive 'Add an unrelated decision'."],
 ["Required-condition coverage", "Covered required conditions / required conditions of the story (Requirements sheet of Diagram_Baselines.xlsx; each of the 10 stories has one condition, C1). Baseline statuses come from the reviewed coverage: a condition may be carried by a decision or by a trigger action. Coverage is undefined for stories without required conditions."],
 ["Baseline rule", "Changes acting on a condition only target conditions that are Covered in the baseline and carried by a decision. 'Only decision label covering a required condition' means that decision is the condition's single carrier (no second decision and no trigger action). Missing conditions (S032-DSK, S130-DSK) and trigger-action-only conditions (S057 ×5, S012-GPT) can only receive an unrelated decision."],
 ["Change details", f"Unrelated conditions ({', '.join(mut5.UNRELATED_CONDS)}) share no content word with any requirement of the story. Equivalent, negation-reversed and relation-flipped wordings are hand-written per label (Variants sheet). No required condition in the sample contains a numerical threshold; 'threshold or Boolean relationship' flips the relation where the condition has one (late ↔ early, after ↔ before, behind ↔ ahead of schedule) and otherwise changes the Boolean form from p to p AND q with an unrelated conjunct ('{mut5.CONJ.strip()}'). Unrelated and duplicate decisions are inserted as complete if…else…endif blocks with one neutral action. Restore: the incomplete version relabels the condition's only decision with an unrelated condition; the restored version puts the label back (= baseline text)."],
 ["Expected response", "Per change, quantified as baseline coverage → expected coverage (with Δ and the condition whose status changes) plus the expected structural change."],
 ["Checks", "Each mutant is parsed: decision labels and structure change exactly as specified; remaining carriers as predicted; unrelated text matches no requirement; restored = baseline; all versions render, stay DMC-consistent, parse with the GED script, and keep reachability and soundness. These confirm the edits and their coverage preconditions; whether an automatic condition-coverage tool reproduces the expected values is the next test."],
 ["Lexical note", "Token distance (GED script's measure) between new label and condition text is listed. 'not' is a stop word in that measure, so a negation reversal can leave the lexical distance unchanged — exactly the case a purely lexical matcher would miss."],
 ["Negated-form decisions", "Some baselines test the condition in negated form, so that the required behaviour sits on the no-branch (e.g. S130-CLA 'Book is available?', S130-GRK 'Book available?', S018-GPT/CLA 'Is user progressing toward milestones?'). Reversing such a decision's negation produces wording that literally matches the story ('Book is not available?') while the branches now send the required case to the wrong actions. The expected response ('loses its match') refers to the condition as it acts in the flow; a matcher that only compares label text would wrongly keep it."],
]
sheet("README", ["Item", "Detail"], readme, [22, 140], first=True)
summ = [[NAMES[k], sum(r[4] == NAMES[k] for r in rows), sum(r[4] == NAMES[k] and r[12] for r in rows), sum(r[4] == NAMES[k] and r[-1] == "Yes" for r in rows),
         sum(r[4] == NAMES[k] and r[17] is not None and r[17] < 0 for r in rows), sum(r[4] == NAMES[k] and r[17] == 0 for r in rows)] for k in TYPES]
summ.append(["All", len(rows), sum(1 for r in rows if r[12]), sum(r[-1] == "Yes" for r in rows), sum(1 for r in rows if r[17] is not None and r[17] < 0), sum(1 for r in rows if r[17] == 0)])
sheet("Summary", ["Change", "Mutants", "Of which in stories with a required condition", "Edit realised as specified", "Expected coverage lower", "Expected coverage unchanged"],
      summ, [70, 9, 12, 12, 10, 10])
sheet("Mutants", ["Mutant", "Baseline", "Story #", "Model", "Change", "Exact edit", "Assignment note", "Expected response", "Expected values",
                  "Target condition", "Condition text", "Baseline covered", "Required conditions", "Baseline coverage", "Incomplete covered (restore)",
                  "Expected covered", "Expected coverage", "Expected Δ covered", "Checks", "Lexical distance (information)", "Edit realised as specified"],
      rows, [15, 13, 7, 9, 30, 52, 24, 42, 50, 8, 28, 8, 8, 8, 9, 8, 8, 8, 50, 40, 10], flag=(21,))
sheet("Variants", ["Condition label", "Equivalent expression", "Negation reversed", "Relation flipped (threshold/Boolean)", "Boolean form p AND q"],
      [[k, v[0], v[1], v[2] or "—", k.rstrip("?") + mut5.CONJ] for k, v in V.items()], [36, 40, 36, 30, 46])
sheet("PlantUML code", ["Mutant", "Baseline", "Change", "Baseline PlantUML", "Incomplete version (restore only)", "Mutant PlantUML"], codes, [15, 13, 30, 55, 55, 55])
wb.save(config.out("5_ccov", "Mutants_Round5_Conditions_20Stories.xlsx")); print("saved")
