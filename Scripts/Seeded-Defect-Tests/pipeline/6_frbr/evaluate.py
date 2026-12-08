"""Round 6 (FR/BR): run frbr_analysis.py (FRBR-2.0, unmodified) and compare. Writes results/6_frbr/frbr2_results.json.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json, sys
import numpy as np, openpyxl
from collections import Counter

F = config.load_metric("frbr_analysis")           # FRBR-2.0, unmodified
F.load_ged_module(config.metric("ged_analysis"))
F.self_test()
wb = openpyxl.load_workbook(config.out("6_frbr", "Mutants_Round6_Reachability_20Stories.xlsx"))
H = [c.value for c in wb["Mutants"][1]]
MR = {r[0]: dict(zip(H, r)) for r in wb["Mutants"].iter_rows(min_row=2, values_only=True)}
CODES = {r[0]: r for r in wb["PlantUML code"].iter_rows(min_row=2, values_only=True)}
# Expected under FRBR-2.0 semantics, stated before running: (unreachable nodes, trap nodes, implicit ends, nodes not reaching a stop)
EXP = {"Add an action with no route from the start, but with an outgoing route to the final node": (2, 0, 0, 0),
       "Reconnect that action so it becomes reachable from the start": (0, 0, 0, 0),
       "Create a reachable branch entering a closed loop with no route to an explicit final node": (0, 0, 0, 4),   # loop entry, action, decision, terminate
       "Restore an exit from that branch to the final node": (0, 0, 0, 0),
       "Add an isolated action with neither incoming nor outgoing connections": (1, 0, 1, 1),                      # itself an implicit end
       "Change only labels or display settings": (0, 0, 0, 0)}
FIRST = {"Reconnect that action so it becomes reachable from the start": (2, 0, 0, 0),
         "Restore an exit from that branch to the final node": (0, 0, 0, 4)}
def vec(r):
    return (r["n_unreachable"], r["n_trap"], r["n_implicit_end"], round(r["n_nodes"] * (1 - r["br_strict_prop"])))
D, REP = config.diagrams()
AB = {"ChatGPT": "GPT", "Claude": "CLA", "DeepSeek": "DSK", "Gemini": "GEM", "Grok": "GRK"}
init = []
for d in [x for x in D if x["set"] == "Sample20"] + [x for x in REP if x["set"] == "Sample20"]:
    bid = f"S{d['num']:03d}-{AB[d['model']]}" + ("-R1" if d.get("id_suffix") else "")
    r = F.analyse_diagram(d["code"])
    init.append(dict(id=bid, parse_ok=r["parse_ok"], any_defect=r.get("any_defect"), implicit=r.get("implicit_end"), br_strict=r.get("br_strict_defect"),
                     repairs=r.get("repairs"), n=r.get("n_nodes")))
rows = []
for mid, m in MR.items():
    ch = m["Change"]; bcode, first, mcode = CODES[mid][3], CODES[mid][4], CODES[mid][5]
    rb, rm = F.analyse_diagram(bcode), F.analyse_diagram(mcode)
    ok = vec(rb) == (0, 0, 0, 0) and vec(rm) == EXP[ch]
    # agreement with round 6 (GED-parser FR and stop-only BR)
    fr_r6 = abs(rm["fr_prop"] - m["Expected FR (GED parser)"]) < 5e-5
    brs_r6 = abs(rm["br_strict_prop"] - m["Expected BR (GED parser)"]) < 5e-5
    rec = dict(mid=mid, base=m["Baseline"], change=ch, exp=EXP[ch], obs=vec(rm), n=rm["n_nodes"],
               fr=rm["fr_prop"], br=rm["br_prop"], brs=rm["br_strict_prop"], fr_def=rm["fr_defect"], br_def=rm["br_defect"], brs_def=rm["br_strict_defect"],
               implicit=rm["implicit_end"], any=rm["any_defect"], unreach=rm["unreachable_nodes"], traps=rm["trap_nodes"],
               r6_fr=m["Expected FR (GED parser)"], r6_br=m["Expected BR (GED parser)"], fr_r6=fr_r6, brs_r6=brs_r6, first=None)
    if first != "—":
        rf = F.analyse_diagram(first)
        rec["first"] = dict(obs=vec(rf), exp=FIRST[ch], fr=rf["fr_prop"], br=rf["br_prop"], brs=rf["br_strict_prop"], any=rf["any_defect"], brs_def=rf["br_strict_defect"])
        ok = ok and vec(rf) == FIRST[ch]
    rec["ok"] = bool(ok)
    rows.append(rec)
json.dump(dict(init=init, rows=rows), open(config.out("6_frbr", "frbr2_results.json"), "w"))
print("initial: parsed", sum(x["parse_ok"] for x in init), "any defect", sum(bool(x["any_defect"]) for x in init), "implicit end", sum(bool(x["implicit"]) for x in init),
      "br_strict defect", sum(bool(x["br_strict"]) for x in init), "repairs", [x["id"] for x in init if x["repairs"]])
for ch in EXP:
    s = [r for r in rows if r["change"] == ch]
    print(f"{ch[:58]:58s} n={len(s)} exact {sum(r['ok'] for r in s)} | any defect {sum(r['any'] for r in s)} FR def {sum(r['fr_def'] for r in s)} BR def {sum(r['br_def'] for r in s)} "
          f"BRstrict def {sum(r['brs_def'] for r in s)} implicit {sum(r['implicit'] for r in s)} | FR=r6 {sum(r['fr_r6'] for r in s)} BRstrict=r6 BR {sum(r['brs_r6'] for r in s)}")
for r in rows:
    if not r["ok"]: print("MISS", r["mid"], r["change"][:30], r["obs"], r["exp"], r["first"])
