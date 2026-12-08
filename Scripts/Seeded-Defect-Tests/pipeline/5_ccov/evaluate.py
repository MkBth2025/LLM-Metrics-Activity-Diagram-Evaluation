"""Round 5 (CCov): run ccov_analysis.py (CCOV-2.0, unmodified, with RAC-2.0 and GED-2.0) and compare.
Writes results/5_ccov/ccov2_results.json.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json, sys, re, copy
from collections import Counter
import numpy as np, openpyxl

C = config.load_metric("ccov_analysis")             # CCOV-2.0, unmodified (with RAC-2.0 and GED-2.0)
C.load_modules(config.metric("rac_analysis"), config.metric("ged_analysis"))
G = C.R.G
import mut5
from coverage import COV
TAU = 0.5
wb = openpyxl.load_workbook(config.out("5_ccov", "Mutants_Round5_Conditions_20Stories.xlsx"))
H = [c.value for c in wb["Mutants"][1]]
MR = {r[0]: dict(zip(H, r)) for r in wb["Mutants"].iter_rows(min_row=2, values_only=True)}
CODES = {r[0]: r for r in wb["PlantUML code"].iter_rows(min_row=2, values_only=True)}
KIND = {v: k for k, v in mut5.NAMES.items()}
D, REP = config.diagrams()
AB = {"ChatGPT": "GPT", "Claude": "CLA", "DeepSeek": "DSK", "Gemini": "GEM", "Grok": "GRK"}
STORY, BCODE = {}, {}
for d in [x for x in D if x["set"] == "Sample20"] + [x for x in REP if x["set"] == "Sample20"]:
    bid = f"S{d['num']:03d}-{AB[d['model']]}" + ("-R1" if d.get("id_suffix") else "")
    STORY[bid] = d["story"]; BCODE[bid] = d["code"]
CONDS = {}
def conds(story):
    if story not in CONDS:
        CONDS[story] = C.story_conditions(story)[0]
    return CONDS[story]

def score_graph(cs, g):
    units, succ = C.evidence_units(g)
    res = [C.score_condition(c, g, units, succ, TAU) for c in cs]
    lv = np.array([r["level"] for r in res])
    return dict(ccov=float(np.mean(lv >= 2)), level=int(lv.max()) if len(lv) else None, graded=float(np.mean(lv)) / 3,
                res=res)

def score(cs, code):
    g = G.parse_diagram(code)[0]
    return score_graph(cs, g)

def fmt_ev(res, g=None):
    return "; ".join(f"L{r['level']} (pred {r['pred_score']:.2f}, evidence '{r['evidence_label']}')" for r in res)

init = []
for bid, code in BCODE.items():
    cs = conds(STORY[bid])
    num = int(bid[1:4]); rc = mut5.req_conds(num)
    rev = (sum(COV[(bid, r[0])][0] == "Covered" for r in rc) / len(rc)) if rc else None
    if cs:
        s = score(cs, code)
        init.append(dict(id=bid, conds="; ".join(f"{c.cond_id} {c.marker} '{c.predicate}'" for c in cs), ccov=s["ccov"], level=s["level"], ev=fmt_ev(s["res"]), reviewed=rev))
    else:
        init.append(dict(id=bid, conds="", ccov=None, level=None, ev="", reviewed=rev))

rows = []
for mid, m in MR.items():
    bid, kind = m["Baseline"], KIND[m["Change"]]
    bcode, inc, mcode = CODES[mid][3], CODES[mid][4], CODES[mid][5]
    cs = conds(STORY[bid])
    rec = dict(mid=mid, base=bid, change=m["Change"], kind=kind, defined=bool(cs), target=m["Target condition"], condtext=m["Condition text"],
               req_delta=m["Expected Δ covered"])
    if not cs:
        rec.update(why="The story has no condition the script recognises; CCov is undefined before and after.", agree=None, script_ok=True)
        rows.append(rec); continue
    gb = G.parse_diagram(bcode)[0]
    sb, sm = score_graph(cs, gb), score(cs, mcode)
    si = score(cs, inc) if kind == "RESTORE_COND" else None
    old = None
    mm = re.search(r"decision \S+ '(.*?)' (?:→|\(line)", m["Exact edit"] or "")
    if mm and kind in ("REPLACE_DEC", "RESTORE_COND", "NEGATE", "THRESHOLD_BOOL", "EQUIV_COND"):
        old = G.normalize(mm.group(1))
    # script-level prediction: edited decision no longer matches (label blanked); unchanged for equivalent/unrelated/duplicate
    if old is not None and kind != "EQUIV_COND":
        ge = copy.deepcopy(gb); d = next(i for i, (t, l) in enumerate(zip(ge.types, ge.labels)) if t == "decision" and l == old)
        ge.labels[d] = ""
        pe = score_graph(cs, ge)
    else:
        pe = sb
    obs = si if kind == "RESTORE_COND" else sm
    script_ok = abs(obs["ccov"] - pe["ccov"]) < 1e-12 and (kind != "RESTORE_COND" or abs(sm["ccov"] - sb["ccov"]) < 1e-12)
    sd = obs["ccov"] - sb["ccov"]
    rd = -1 if kind == "RESTORE_COND" else (rec["req_delta"] if rec["req_delta"] is not None else 0)
    agree = bool(np.sign(round(sd, 9)) == np.sign(rd))
    # explanation
    ev_b = sb["res"][0]
    ev_on_old = old is not None and G.normalize(ev_b["evidence_label"]).startswith(old)
    if kind in ("REPLACE_DEC", "RESTORE_COND", "NEGATE", "THRESHOLD_BOOL"):
        if sb["ccov"] == 0:
            why = f"No L2 in the baseline (best evidence: L{ev_b['level']}, '{ev_b['evidence_label']}'), so nothing can be lost."
        elif obs["ccov"] < sb["ccov"]:
            why = "The edited decision was the condition's L2 evidence; with the altered label the condition falls below L2."
        elif pe["ccov"] < sb["ccov"]:
            why = {"NEGATE": "Expected loss not registered: the reversed label still matches (polarity is left to human coders).",
                   "THRESHOLD_BOOL": "Expected loss not registered: the altered label still shares enough predicate words (relation flip / extra conjunct not penalised).",
                   }.get(kind, "Expected loss not registered: the new label still matches the predicate.")
        else:
            why = "Another decision or event node also carries the condition at L2, so coverage is kept."
    elif kind == "EQUIV_COND":
        why = "Equivalent wording kept L2." if obs["ccov"] >= sb["ccov"] else "Equivalent wording fell below L2 (fewer than half of the predicate words matched)."
    elif kind == "ADD_UNRELATED_DEC":
        why = "Unrelated decision matched nothing." if abs(sd) < 1e-12 else "Unrelated decision changed coverage."
    else:
        why = "Duplicate condition cannot raise a capped share." if abs(sd) < 1e-12 else "Unexpected change."
    rec.update(cb=sb["ccov"], cm=sm["ccov"], ci=None if si is None else si["ccov"], lb=sb["level"], lm=sm["level"], li=None if si is None else si["level"],
               pred=pe["ccov"], ev_b=fmt_ev(sb["res"]), ev_m=fmt_ev(sm["res"]), ev_i=None if si is None else fmt_ev(si["res"]),
               old=old, script_ok=bool(script_ok), agree=agree, why=why,
               conds="; ".join(f"{c.cond_id} {c.marker} '{c.predicate}'" for c in cs))
    rows.append(rec)
json.dump(dict(init=init, rows=rows), open(config.out("5_ccov", "ccov2_results.json"), "w"), default=float)
both = [x for x in init if x["ccov"] is not None and x["reviewed"] is not None]
print("initial: defined", sum(x["ccov"] is not None for x in init), "both", len(both), "equal", sum(abs(x["ccov"] - x["reviewed"]) < 1e-9 for x in both),
      "mean", round(np.mean([x["ccov"] for x in both]), 3), "reviewed", round(np.mean([x["reviewed"] for x in both]), 3))
for k in mut5.TYPES:
    s = [x for x in rows if x["kind"] == k]; sd_ = [x for x in s if x["defined"]]
    print(f"{k:18s} n={len(s)} defined={len(sd_)} script-level {sum(x['script_ok'] for x in s)} agree {sum(bool(x['agree']) for x in sd_)} "
          f"Δ {Counter(round(((x['ci'] if k == 'RESTORE_COND' else x['cm']) - x['cb']), 3) for x in sd_)}")
for x in rows:
    if not x["script_ok"]:
        print("MISS", x["mid"], x["kind"], x.get("cb"), x.get("cm"), x.get("ci"), x.get("pred"), x["why"][:120])
