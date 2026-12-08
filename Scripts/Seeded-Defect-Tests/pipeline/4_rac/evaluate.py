"""Round 4 (RAC): run rac_analysis.py (RAC-2.0, unmodified; spaCy and WordNet from vendor/) and compare.
Writes results/4_rac/rac2_results.json.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json, sys, re
from collections import Counter
import numpy as np
import openpyxl

R = config.load_metric("rac_analysis")                # RAC-2.0, unmodified
R.load_resources(config.metric("ged_analysis"))
G = R.G
import mut4
from coverage import COV

TAU = 0.5                                             # the script's default
wb = openpyxl.load_workbook(config.out("4_rac", "Mutants_Round4_RAC_20Stories.xlsx"))
H = [c.value for c in wb["Mutants"][1]]
MR = {r[0]: dict(zip(H, r)) for r in wb["Mutants"].iter_rows(min_row=2, values_only=True)}
CODES = {r[0]: r for r in wb["PlantUML code"].iter_rows(min_row=2, values_only=True)}
KIND = {v: k for k, v in mut4.NAMES.items()}
D, REP = config.diagrams()
AB = {"ChatGPT": "GPT", "Claude": "CLA", "DeepSeek": "DSK", "Gemini": "GEM", "Grok": "GRK"}
STORY, BCODE = {}, {}
for d in [x for x in D if x["set"] == "Sample20"] + [x for x in REP if x["set"] == "Sample20"]:
    bid = f"S{d['num']:03d}-{AB[d['model']]}" + ("-R1" if d.get("id_suffix") else "")
    STORY[bid] = d["story"]; BCODE[bid] = d["code"]
REQS = {}
def goal_reqs(story):
    if story not in REQS:
        REQS[story] = [r for r in R.story_requirements(story)[0] if r.source == "goal"]
    return REQS[story]


def cands(code):
    g, err, _, _ = G.parse_diagram(code)
    assert g is not None, err
    return R.candidates(g)


def rac(reqs, cs):
    return R.coverage(reqs, cs, TAU)["rac"]


def matches(reqs, cs):
    """Per requirement: candidates scoring >= tau (node, label, score)."""
    out = []
    for r in reqs:
        out.append([(c["node"], c["label"], round(R.score(r, c)[0], 3)) for c in cs if R.score(r, c)[0] >= TAU])
    return out


def rtxt(r):
    return f"{r.req_id}: {r.verb} {r.object_text}".strip()


# ------------------------------------------------------------------ initial sample
init = []
for bid, code in BCODE.items():
    reqs = goal_reqs(STORY[bid]); cs = cands(code); v = rac(reqs, cs); mt = matches(reqs, cs)
    num = int(bid[1:4]); acts = mut4.req_actions(num)
    rev = sum(COV[(bid, a[0])][0] == "Covered" for a in acts) / len(acts) if (bid, acts[0][0]) in COV else None
    init.append(dict(id=bid, reqs=[rtxt(r) for r in reqs], rac=v, reviewed=rev,
                     matches="; ".join(f"{rtxt(r)} ← " + (", ".join(f"'{l}' ({s})" for _, l, s in m) or "none") for r, m in zip(reqs, mt))))

# ------------------------------------------------------------------ mutants
rows = []
for mid, m in MR.items():
    bid, kind = m["Baseline"], KIND[m["Change"]]
    bcode, inc, mcode = CODES[mid][3], CODES[mid][4], CODES[mid][5]
    reqs = goal_reqs(STORY[bid]); cb = cands(bcode); mt = matches(reqs, cb)
    vb, vm = rac(reqs, cb), rac(reqs, cands(mcode))
    vi = rac(reqs, cands(inc)) if kind == "RESTORE" else None
    edit = m["Exact edit"]; old = None
    if kind in ("REPLACE_ONLY", "VERB_OBJECT", "EQUIV"):
        old = G.normalize(re.search(r"action \S+ '(.*?)' → '", edit).group(1))
    elif kind == "RESTORE":
        old = G.normalize(re.search(r"removed \S+ '(.*?)' \(lines", edit).group(1))
    # script-level expectation: the edited candidate loses its matches (new unrelated text matches nothing); others unchanged
    if old is not None and kind != "EQUIV":
        node_rm = next(c["node"] for c in cb if c["label"] == old)
        exp_cov = sum(any(n != node_rm for n, _, _ in mm) for mm in mt)
        lost = [rtxt(r) for r, mm in zip(reqs, mt) if mm and all(n == node_rm for n, _, _ in mm)]
    else:
        node_rm, lost = None, []
        exp_cov = sum(bool(mm) for mm in mt)
    exp_after = exp_cov / len(reqs)
    if kind == "RESTORE":
        exp_inc, exp_m = exp_after, vb
        script_ok = abs(vi - exp_inc) < 1e-12 and abs(vm - exp_m) < 1e-12
    else:
        exp_inc, exp_m = None, exp_after
        script_ok = abs(vm - exp_m) < 1e-12
    req_delta = m["Expected Δ covered"]
    sd = (vi - vb) if kind == "RESTORE" else (vm - vb)
    rd = -1 if kind == "RESTORE" else req_delta
    agree = bool(np.sign(round(sd, 9)) == np.sign(rd))
    # explanation
    if kind in ("REPLACE_ONLY", "VERB_OBJECT", "RESTORE"):
        by_edit = [rtxt(r) for r, mm in zip(reqs, mt) if any(n == node_rm for n, _, _ in mm)]
        if lost:
            why = f"The edited action was the only match for {lost}; the match is lost."
        elif by_edit:
            why = f"The edited action matched {by_edit}, but another candidate also matches, so coverage is kept."
        else:
            why = ("The edited action matched no goal requirement in the baseline: the round-4 target requirement "
                   f"('{m['Requirement text']}') has no corresponding requirement in the script's goal inventory, or the action did not reach 0.5.")
        if kind == "VERB_OBJECT" and vm > exp_m + 1e-12:
            why += " The altered label still matched (false positive)."
    elif kind == "EQUIV":
        by_old = [rtxt(r) for r, mm in zip(reqs, mt) if any(l == old for _, l, _ in mm)]
        if vm < vb - 1e-12:
            why = "The equivalent wording lost the match."
        elif by_old:
            only = [rtxt(r) for r, mm in zip(reqs, mt) if mm and all(l == old for _, l, _ in mm)]
            why = (f"The equivalent wording kept the match for {only} on its own." if only else f"Kept: the original matched {by_old}, and other candidates also match.")
        else:
            why = "The original label matched no goal requirement, so the rewording cannot change RAC."
    elif kind == "ADD_UNRELATED":
        why = "The unrelated action matched no requirement." if abs(vm - vb) < 1e-12 else "The unrelated action matched a requirement (false positive)."
    else:
        why = "A duplicate cannot add or remove coverage." if abs(vm - vb) < 1e-12 else "Unexpected change."
    # equivalence: did the reworded label itself still match (when the original matched)?
    eq_info = ""
    if kind == "EQUIV":
        new = G.normalize(re.search(r"→ '(.*?)' \(line", edit).group(1))
        cm = cands(mcode)
        for r, mm in zip(reqs, mt):
            if any(l == old for _, l, _ in mm):
                so = max(R.score(r, c)[0] for c in cb if c["label"] == old)
                sn = max((R.score(r, c)[0] for c in cm if c["label"] == new), default=0.0)
                eq_info += f"{rtxt(r)}: original label score {so:.2f}, reworded label score {sn:.2f}. "
    rows.append(dict(mid=mid, base=bid, change=m["Change"], kind=kind, reqs=[rtxt(r) for r in reqs],
                     matches="; ".join(f"{rtxt(r)} ← " + (", ".join(f"'{l}' ({s})" for _, l, s in mm) or "none") for r, mm in zip(reqs, mt)),
                     vb=vb, vm=vm, vi=vi, exp_m=exp_m, exp_inc=exp_inc, script_ok=bool(script_ok), req_delta=req_delta, agree=agree,
                     why=why, target=m["Target requirement"], reqtext=m["Requirement text"], eq_info=eq_info.strip(),
                     req_rac=(m["Baseline RAC"], m["Expected RAC"])))
json.dump(dict(init=init, rows=rows), open(config.out("4_rac", "rac2_results.json"), "w"))
iv = [x for x in init if x["reviewed"] is not None]
print(f"initial: mean RAC-2.0 {np.mean([x['rac'] for x in iv]):.3f}, reviewed {np.mean([x['reviewed'] for x in iv]):.3f}, equal {sum(abs(x['rac'] - x['reviewed']) < 1e-9 for x in iv)}/{len(iv)}")
for k in mut4.TYPES:
    s = [x for x in rows if x["kind"] == k]
    print(f"{k:14s} n={len(s)} script-level {sum(x['script_ok'] for x in s)} agree-round4 {sum(x['agree'] for x in s)} "
          f"Δ {Counter(round(((x['vi'] if k == 'RESTORE' else x['vm']) - x['vb']), 3) for x in s)}")
for x in rows:
    if not x["script_ok"]:
        print("SCRIPT-LEVEL MISS", x["mid"], x["kind"], x["vb"], x["vm"], x["vi"], x["exp_m"], x["exp_inc"], x["why"])
