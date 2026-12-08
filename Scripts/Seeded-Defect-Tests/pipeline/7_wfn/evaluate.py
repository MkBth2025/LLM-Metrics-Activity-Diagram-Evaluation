"""Round 7 (workflow soundness): run wfn_analysis.py (WFN-2.0, unmodified) with metrics/frbr_shared.py as its
FR/BR module and compare. Writes results/7_wfn/wfn_results.json.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json, sys
import openpyxl

import wfn_analysis as W                                 # uploaded script, unmodified
W.load_modules(config.metric("frbr_shared"), config.metric("ged_analysis"))
CH = ("wf_structure", "option", "proper", "no_dead", "sound")
# Expected outcomes under the script's semantics, derived from its documented mapping BEFORE running:
#   UML: stop cancels other tokens; kill/detach consume their token. Classical: every final puts a token in o; only [o] is proper.
EXP = {
 "Introduce a reachable deadlock": dict(uml=(1, 0, 1, 1, 0), classical=(1, 0, 0, 1, 0)),          # detached alternative: join waits; classical: detach token in o + waiting token
 "Allow a token to reach the sink while another token remains elsewhere": dict(uml=(1, 1, 1, 1, 1), classical=(1, 0, 0, 1, 0)),  # UML: stop cancels the second token
 "Introduce a transition that can never become enabled": dict(uml=(0, 1, 1, 0, 0), classical=(0, 1, 1, 0, 0)),
 "Repair the synchronization or connection responsible for the verified failure": dict(uml=(1, 1, 1, 1, 1), classical=(1, 1, 1, 1, 1)),
 "Insert an ordinary sequential action into a verified sound flow": dict(uml=(1, 1, 1, 1, 1), classical=(1, 1, 1, 1, 1)),
 "Change only labels, leaving the Petri-net structure unchanged": dict(uml=(1, 1, 1, 1, 1), classical=(1, 1, 1, 1, 1)),
}
FAIL_KIND = {"Introduce a reachable deadlock": "DL", "Allow a token to reach the sink while another token remains elsewhere": "IM",
             "Introduce a transition that can never become enabled": "DT"}
wb = openpyxl.load_workbook(config.out("7_wfn", "Mutants_Round7_Soundness_20Stories.xlsx"))
H = [c.value for c in wb["Mutants"][1]]
MR = {r[0]: dict(zip(H, r)) for r in wb["Mutants"].iter_rows(min_row=2, values_only=True)}
CODES = {r[0]: r for r in wb["PlantUML code"].iter_rows(min_row=2, values_only=True)}

def vec(rec, sem):
    return tuple(int(bool(rec[f"{sem}_{c}"] if c != "wf_structure" else rec["wf_structure"])) for c in CH)

D, REP = config.diagrams()
AB = {"ChatGPT": "GPT", "Claude": "CLA", "DeepSeek": "DSK", "Gemini": "GEM", "Grok": "GRK"}
init = []
for d in [x for x in D if x["set"] == "Sample20"] + [x for x in REP if x["set"] == "Sample20"]:
    bid = f"S{d['num']:03d}-{AB[d['model']]}" + ("-R1" if d.get("id_suffix") else "")
    r = W.analyse_diagram(d["code"])
    init.append(dict(id=bid, parse_ok=r["parse_ok"], uml=vec(r, "uml") if r["parse_ok"] else None, classical=vec(r, "classical") if r["parse_ok"] else None,
                     repairs=r.get("repairs", ""), places=r.get("places"), trans=r.get("transitions"), markings=r.get("uml_markings")))
rows = []
for mid, m in MR.items():
    ch = m["Change"]; bcode, first, mcode = CODES[mid][3], CODES[mid][4], CODES[mid][5]
    rb, rm = W.analyse_diagram(bcode), W.analyse_diagram(mcode)
    rec = dict(mid=mid, base=m["Baseline"], change=ch, repaired=m["Repaired failure (repair only)"],
               b_uml=vec(rb, "uml"), b_cl=vec(rb, "classical"), m_uml=vec(rm, "uml"), m_cl=vec(rm, "classical"),
               e_uml=EXP[ch]["uml"], e_cl=EXP[ch]["classical"], cancel=bool(rm["uml_cancellation_used"]),
               net=(rb["places"], rm["places"], rb["transitions"], rm["transitions"], rb["uml_markings"], rm["uml_markings"]),
               witness=dict(uml_deadlocks=rm["uml_deadlock_markings"], uml_livelocks=rm["uml_livelock_markings"], cl_improper=rm["classical_improper_markings"],
                            dead_nodes=rm["uml_dead_nodes"], cl_deadlocks=rm["classical_deadlock_markings"]),
               # round-7 recorded expectation (baseline pipeline's classical mapping): option, proper, no dead
               r7=tuple(int(m[f"Expected: {c}"] == "Yes") for c in ("option to complete", "proper completion", "no dead transitions")))
    ok = rec["m_uml"] == rec["e_uml"] and rec["m_cl"] == rec["e_cl"] and rec["b_uml"] == (1,) * 5 and rec["b_cl"] == (1,) * 5
    if first != "—":
        rf = W.analyse_diagram(first); fk = m["Repaired failure (repair only)"]
        rec.update(f_uml=vec(rf, "uml"), f_cl=vec(rf, "classical"), fe_uml=EXP[fk]["uml"], fe_cl=EXP[fk]["classical"])
        ok = ok and rec["f_uml"] == rec["fe_uml"] and rec["f_cl"] == rec["fe_cl"]
    if ch.startswith("Change only labels"):
        ok = ok and rec["net"][0] == rec["net"][1] and rec["net"][2] == rec["net"][3] and rec["net"][4] == rec["net"][5]
    if ch.startswith("Insert an ordinary"):
        ok = ok and (rec["net"][1] - rec["net"][0], rec["net"][3] - rec["net"][2]) == (1, 1)
    if ch.startswith("Allow a token"):
        ok = ok and rec["cancel"]
    rec["ok"] = bool(ok)
    # agreement of the script's verdicts with the round-7 recorded check outcomes (option, proper, no dead)
    rec["r7_vs_uml"] = rec["m_uml"][1:4] == rec["r7"]; rec["r7_vs_cl"] = rec["m_cl"][1:4] == rec["r7"]
    rows.append(rec)
json.dump(dict(init=init, rows=rows), open(config.out("7_wfn", "wfn_results.json"), "w"))
print("initial parsed", sum(x["parse_ok"] for x in init), "/", len(init), "| UML sound", sum(x["uml"] == (1,) * 5 for x in init if x["uml"]),
      "| classical sound", sum(x["classical"] == (1,) * 5 for x in init if x["classical"]), "| repairs", [x["id"] for x in init if x["repairs"]])
for ch in EXP:
    s = [r for r in rows if r["change"] == ch]
    print(f"{ch[:60]:60s} n={len(s)} as expected {sum(r['ok'] for r in s)} | r7 agrees UML {sum(r['r7_vs_uml'] for r in s)} classical {sum(r['r7_vs_cl'] for r in s)}")
for r in rows:
    if not r["ok"]:
        print("MISS", r["mid"], r["change"][:30], r["m_uml"], r["e_uml"], r["m_cl"], r["e_cl"], r.get("f_uml"), r.get("fe_uml"), r.get("f_cl"), r.get("fe_cl"), r["net"])
