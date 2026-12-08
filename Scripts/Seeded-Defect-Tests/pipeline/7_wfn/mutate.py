"""Round 7 (workflow soundness): reachable deadlock, token left behind, never-enabled transition, repair,
sequential insertion, label-only change (seed 173205). Writes results/7_wfn/Mutants_Round7_Soundness_20Stories.xlsx.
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

SEED = 173205
TYPES = ["DEADLOCK", "IMPROPER", "DEAD_TRANSITION", "REPAIR", "INSERT_SEQ", "LABELS"]
NAMES = {"DEADLOCK": "Introduce a reachable deadlock",
         "IMPROPER": "Allow a token to reach the sink while another token remains elsewhere",
         "DEAD_TRANSITION": "Introduce a transition that can never become enabled",
         "REPAIR": "Repair the synchronization or connection responsible for the verified failure",
         "INSERT_SEQ": "Insert an ordinary sequential action into a verified sound flow",
         "LABELS": "Change only labels, leaving the Petri-net structure unchanged"}
DL = ["fork", "  :Prepare shipment;", "fork again", "  if (Courier available?) then (yes)", "    :Book courier;", "  else (no)", "    :Cancel booking;",
      "    detach", "  endif", "end fork"]
IM = ["fork", "  :Notify supervisor;", "fork again", "  :Update audit log;", "end merge"]
DEAD_ACT, INS = "Archive dormant record", "Record intermediate checkpoint"
CHECKS = ("option to complete", "proper completion", "no dead transitions")
EXPECT = {"DEADLOCK": (False, True, True), "IMPROPER": (True, False, True), "DEAD_TRANSITION": (True, True, False),
          "REPAIR": (True, True, True), "INSERT_SEQ": (True, True, True), "LABELS": (True, True, True)}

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


def petri(code):
    g, left = mut2.graph_of(code)
    net = core.to_petri(mut2.as_core(g), left); a = core.analyse_petri(net)
    return dict(option=a["option_to_complete"], proper=a["proper_completion"], nodead=not a["dead_transitions"], sound=a["sound"],
                dead=a["dead_transitions"], deadlocks=a["deadlocks"], improper=a["improper_examples"], places=a["places"], trans=a["transitions"], states=a["states"])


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


def failure_version(kind, L, pts, b):
    """Return (code lines, description, repair function, point) for one of the three failures."""
    ei = end_index(L)
    if kind == "DEAD_TRANSITION":
        out = L[:ei] + [f":{DEAD_ACT};", "stop"] + L[ei:]
        k, a, e_, nd = rng.choice(pts)
        def repair():
            return L[:e_ + 1] + [f"{ind(L[a])}:{DEAD_ACT};"] + L[e_ + 1:]
        return out, (f"Appended ':{DEAD_ACT};' and 'stop' after the diagram's final stop (line {ei + 1}): no token can ever reach this action, so its transition "
                     f"(and that of its final node) can never fire."), repair, (k, a, e_, nd)
    k, a, e_, nd = rng.choice(pts); i0 = ind(L[a])
    blk = DL if kind == "DEADLOCK" else IM
    out = L[:e_ + 1] + [i0 + x for x in blk] + L[e_ + 1:]
    if kind == "DEADLOCK":
        def repair():
            return [x for x in out if x != i0 + "    detach"]
        d = (f"Inserted after {b['id']}.{nd['id']} '{nd['label']}' (line {e_ + 1}): fork {{ :Prepare shipment; }} fork again {{ if (Courier available?) then (yes) "
             f":Book courier; else (no) :Cancel booking; detach endif }} end fork — when the second alternative is chosen its token never reaches the join, "
             f"which waits forever for both branches (reachable deadlock).")
    else:
        def repair():
            return [x if x != i0 + "end merge" else i0 + "end fork" for x in out]
        d = (f"Inserted after {b['id']}.{nd['id']} '{nd['label']}' (line {e_ + 1}): fork {{ :Notify supervisor; }} fork again {{ :Update audit log; }} end merge — "
             f"the branches are merged instead of synchronised, so two tokens continue and one reaches the final node while the other is still in the flow.")
    return out, d, repair, (k, a, e_, nd)


EXP_TXT = {
 "DEADLOCK": "Option to complete fails (a dead marking is reachable: one token waits at the join, the other has left the flow); proper completion and absence of dead transitions remain satisfied.",
 "IMPROPER": "Proper completion fails (a marking with a token in the sink and another token elsewhere is reachable); option to complete and absence of dead transitions remain satisfied.",
 "DEAD_TRANSITION": "Absence of dead transitions fails (the action's transition and its final node's transition can never fire); option to complete and proper completion remain satisfied.",
 "REPAIR": "The failing version shows exactly the verified failure; after the repair all three behavioural checks are satisfied again.",
 "INSERT_SEQ": "All three behavioural checks remain satisfied.",
 "LABELS": "All three behavioural checks remain satisfied, and the Petri net is unchanged (same places, transitions and reachable markings).",
}

rows, codes = [], []
MUTDIR = config.out("7_wfn", "mut7")  # mutant .puml (and .png) files
for b in base:
    kind = pool.pop(); note = ""
    lines, acts, A, pts = seq_points(b)
    if not pts and kind in ("DEADLOCK", "IMPROPER", "REPAIR", "INSERT_SEQ", "DEAD_TRANSITION"):
        old = kind; kind = "LABELS"; note = f"Drawn change '{NAMES[old]}' had no sequence point; redrawn as '{NAMES[kind]}'."
    L = list(lines); first = None; fkind = None
    p0 = petri(b["code"])
    if kind in ("DEADLOCK", "IMPROPER", "DEAD_TRANSITION"):
        L, desc, _, _ = failure_version(kind, L, pts, b)
    elif kind == "REPAIR":
        fkind = rng.choice(["DEADLOCK", "IMPROPER", "DEAD_TRANSITION"])
        fl, fdesc, rep, _ = failure_version(fkind, L, pts, b)
        first = "\n".join(fl); L = rep()
        how = {"DEADLOCK": "the 'detach' is removed, so the second alternative rejoins its branch and the join receives both tokens",
               "IMPROPER": "'end merge' is replaced by 'end fork', so the two branches are synchronised by a join",
               "DEAD_TRANSITION": "the dormant action is connected into the main flow at a sequence point (its separate stop dropped), so a token can reach it"}[fkind]
        desc = f"Failing version ({NAMES[fkind].lower()}): {fdesc} Repaired version: {how}."
    elif kind == "INSERT_SEQ":
        k, a, e_, nd = rng.choice(pts)
        L = L[:e_ + 1] + [f"{ind(L[a])}:{INS};"] + L[e_ + 1:]
        desc = f"Inserted ':{INS};' after {b['id']}.{nd['id']} '{nd['label']}' (line {e_ + 1}), between two sequential steps."
    else:
        ka = rng.choice([i for i, x in enumerate(acts) if not x[2]]); a, e_, _ = acts[ka]
        L = L[:a] + [f"{ind(L[a])}:{mut2.NEW_ACT};"] + L[e_ + 1:]
        decs = mut2.decision_lines(L)
        extra = ""
        if decs:
            dl = rng.choice(decs); rc = mut2.raw_cond(L[dl])
            if rc:
                L[dl] = L[dl].replace(f"({rc})", f"({mut2.NEW_DEC})", 1); extra = f" and decision label '{rc}' → '{mut2.NEW_DEC}'"
        desc = f"Relabelled action {b['id']}.{A[ka]['id']} '{A[ka]['label']}' → '{mut2.NEW_ACT}'{extra}; nothing else changed."
    mcode = "\n".join(L); mid = b["id"] + "-M7"
    pm = petri(mcode)
    exp = EXPECT[kind]; obs = (pm["option"], pm["proper"], pm["nodead"])
    chk = {"baseline sound (all three checks)": p0["sound"], "three checks as expected": obs == exp}
    if first:
        pf = petri(first)
        chk["failing version shows exactly the verified failure"] = (pf["option"], pf["proper"], pf["nodead"]) == EXPECT[fkind]
    if kind == "INSERT_SEQ":
        chk["net grows by one place and one transition"] = (pm["places"] - p0["places"], pm["trans"] - p0["trans"]) == (1, 1)
    if kind == "LABELS":
        chk["Petri net unchanged (places, transitions, reachable markings)"] = (pm["places"], pm["trans"], pm["states"]) == (p0["places"], p0["trans"], p0["states"])
    gg = gedmod.parse_diagram(mcode)[0]; a1 = dmc.analyse_diagram(mcode)
    chk["GED script parses"] = gg is not None
    dmc_info = "consistent" if a1["dmc_consistent"] else f"inconsistent ({a1['errors'] or a1['warnings']})"
    for nm, code in ([(mid, mcode)] + ([(mid + "-failing", first)] if first else [])):
        p = MUTDIR / f"{nm}.puml"; p.write_text(code, encoding="utf-8")
        chk[f"renders ({'failing version' if nm.endswith('failing') else 'mutant'})"] = config.render(p)
    allok = all(v for v in chk.values() if v is not None)  # None = rendering not checked
    yn = lambda t: "; ".join(f"{c}: {'satisfied' if v else 'FAILS'}" for c, v in zip(CHECKS, t))
    exp_vals = (f"Baseline: {yn((p0['option'], p0['proper'], p0['nodead']))}. " + (f"Failing version: {yn(EXPECT[fkind])}. " if first else "") + f"Expected: {yn(exp)}.")
    obs_vals = ((f"Failing version: {yn((pf['option'], pf['proper'], pf['nodead']))}" + (f" (dead markings e.g. {pf['deadlocks'][0]})" if pf["deadlocks"] else "")
                 + (f" (improper e.g. {pf['improper'][0]})" if pf["improper"] else "") + (f" (dead: {', '.join(pf['dead'])})" if pf["dead"] else "") + ". ") if first else "") + \
        f"Observed: {yn(obs)}" + (f" (dead markings e.g. {pm['deadlocks'][0]})" if pm["deadlocks"] else "") + \
        (f" (improper e.g. {pm['improper'][0]})" if pm["improper"] else "") + (f" (dead: {', '.join(pm['dead'])})" if pm["dead"] else "") + \
        f". Net: places {p0['places']}→{pm['places']}, transitions {p0['trans']}→{pm['trans']}, reachable markings {p0['states']}→{pm['states']}."
    rows.append([mid, b["id"], b["num"], b["model"], NAMES[kind], NAMES[fkind] if fkind else "—", desc, note, EXP_TXT[kind], exp_vals, obs_vals,
                 *["Yes" if v else "No" for v in exp], *["Yes" if v else "No" for v in obs], "Yes" if pm["sound"] else "No",
                 "; ".join(f"{k}: {config.yn(v, 'yes', 'NO')}" for k, v in chk.items()), dmc_info, "Yes" if allok else "NO"])
    codes.append([mid, b["id"], NAMES[kind], b["code"], first or "—", mcode])

json.dump(dict(rows=rows), open(config.out("7_wfn", "mut7_rows.json"), "w"))
print(Counter(r[4] for r in rows)); print("confirmed:", sum(r[-1] == "Yes" for r in rows), "/", len(rows))
print("repair failure kinds:", Counter(r[5] for r in rows if r[5] != "—"))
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
 ["Scope", f"A fresh round: one randomly chosen change per baseline of the 20-story sample (100 baselines; S095-GRK represented by S095-GRK-R1). Seed {SEED}; shuffled pool of the six types (17 each). Every baseline was verified sound beforehand."],
 ["Behavioural checks", "Classical workflow-net soundness, from the full reachability graph of the converted Petri net (same conversion as in Diagram_Baselines.xlsx): (1) option to complete — from every reachable marking a marking with a token in the sink is reachable; (2) proper completion — whenever the sink is marked, no other place holds a token; (3) no dead transitions — every transition fires in some run."],
 ["Change details", "Deadlock: a fork whose second branch makes an exclusive choice; one alternative detaches, so on that path the join never receives the token it requires and waits forever. Token in the sink while another remains: fork … end merge, so both branch tokens pass a merge and continue. Never-enabled transition: an action (with its own stop) after the diagram's final stop — no token can reach it. Repair: starts from one of these three failures (failing version included) and removes the cause — the detach is deleted, 'end merge' becomes 'end fork', or the dormant action is connected into the main flow. Sequential insertion: one action between two sequential steps. Labels: one action and one decision relabelled."],
 ["Expected response", "The outcome of each of the three checks (satisfied / fails), stated per change; for repairs also the failing version's outcome. Each failure type is built to violate exactly one check."],
 ["Checks", "Baseline sound; observed outcomes equal the expected ones (and the failing version shows exactly the verified failure); sequential insertion adds one place and one transition; label changes leave places, transitions and reachable markings unchanged; mutants parse with the GED script and render. The DMC result is recorded for information (statements after the final stop can produce DEAD_MERGE, a correct detection)."],
]
sheet("README", ["Item", "Detail"], readme, [20, 140], first=True)
summ = [[NAMES[k], sum(r[4] == NAMES[k] for r in rows), sum(r[4] == NAMES[k] and r[-1] == "Yes for r in rows" for r in rows) if False else sum(r[4] == NAMES[k] and r[-1] == "Yes" for r in rows),
         " / ".join("satisfied" if v else "FAILS" for v in EXPECT[k])] for k in TYPES]
summ.append(["All", len(rows), sum(r[-1] == "Yes" for r in rows), ""])
sheet("Summary", ["Change", "Mutants", "Expected response confirmed", "Expected: option to complete / proper completion / no dead transitions"], summ, [70, 9, 12, 50])
sheet("Mutants", ["Mutant", "Baseline", "Story #", "Model", "Change", "Repaired failure (repair only)", "Exact edit", "Assignment note", "Expected response",
                  "Expected values", "Observed values", "Expected: option to complete", "Expected: proper completion", "Expected: no dead transitions",
                  "Observed: option to complete", "Observed: proper completion", "Observed: no dead transitions", "Observed: sound", "Checks",
                  "DMC script (information)", "Expected response confirmed"],
      rows, [15, 13, 7, 9, 30, 24, 56, 18, 44, 50, 60, 9, 9, 9, 9, 9, 9, 8, 46, 24, 10], flag=(21,))
sheet("PlantUML code", ["Mutant", "Baseline", "Change", "Baseline PlantUML", "Failing version (repair only)", "Mutant PlantUML"], codes, [15, 13, 30, 55, 55, 55])
wb.save(config.out("7_wfn", "Mutants_Round7_Soundness_20Stories.xlsx")); print("saved")
