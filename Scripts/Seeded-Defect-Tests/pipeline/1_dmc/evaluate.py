"""Round 1 (DMC): run dmc_analysis.py (DMC-3.0, unmodified) on baselines and mutants and compare observed
with expected responses. Writes results/1_dmc/dmc_results.json.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json, re, sys
from collections import Counter
import openpyxl
import pandas as pd

import dmc_analysis as dmc          # the uploaded script, unmodified
import core                         # baseline graph pipeline (for cross-tool comparison only)

JAR = str(config.JAR)
AB = {"ChatGPT": "GPT", "Claude": "CLA", "DeepSeek": "DSK", "Gemini": "GEM", "Grok": "GRK"}
TYPE = {"Add one complete decision–merge structure": "ADD_DM",
        "Remove a complete decision–merge structure and reconnect the remaining flow": "REMOVE_DM",
        "Add one complete fork–join structure": "ADD_FJ",
        "Change connections while preserving all control-node counts": "REWIRE",
        "Change only action or condition wording": "REWORD"}
COLS = ["parse_ok", "dmc_consistent", "dmc_score", "n_structures", "n_if", "n_while", "n_repeat", "n_elif", "n_else",
        "decision_nodes", "merge_nodes", "n_well_formed", "n_fork", "n_concurrency_unbalanced", "n_merge_redundant",
        "n_merge_terminal", "n_unclosed", "n_misnested", "n_orphan_closer", "n_orphan_branch", "n_branch_order",
        "n_dead_merge", "skeleton", "warnings", "errors"]


def analyse(code):
    r = dmc.analyse_diagram(code)
    r["joins"] = r["n_fork"] - r["n_concurrency_unbalanced"]      # closed forks = joins
    return r


# ------------------------------------------------------------------ initial sample (100 originals + repaired copy)
D, REP = config.diagrams()
init = []
for d in [x for x in D if x["set"] == "Sample20"] + [x for x in REP if x["set"] == "Sample20"]:
    did = f"S{d['num']:03d}-{AB[d['model']]}" + ("-R1" if d.get("id_suffix") else "")
    init.append(dict(id=did, story=d["num"], model=d["model"], code=d["code"], **analyse(d["code"])))

# ------------------------------------------------------------------ mutants
wb = openpyxl.load_workbook(config.out("1_dmc", "Mutants_20Stories.xlsx"))
mrows = {r[0]: r for r in wb["Mutants"].iter_rows(min_row=2, values_only=True)}
codes = {r[0]: r for r in wb["PlantUML code"].iter_rows(min_row=2, values_only=True)}
mut = []
for mid, (_, bid, change, bcode, mcode) in codes.items():
    mut.append(dict(id=mid, baseline=bid, change=change, bcode=bcode, code=mcode, **analyse(mcode)))

# ------------------------------------------------------------------ PlantUML check (the script's own checker)
blocks = [r["uml_block"] or None for r in init] + [r["uml_block"] or None for r in mut]
if config.render_enabled():
    res = dmc.plantuml_check(blocks, JAR)
else:                               # no Java / SEEDED_NO_RENDER=1: rendering not checked
    print("[evaluate] PlantUML check skipped", file=sys.stderr)
    res = [(None, "not checked")] * len(blocks)
for r, (ok, msg) in zip(init + mut, res):
    r["renders_ok"], r["plantuml_message"] = ok, msg

base_by_id = {r["id"]: r for r in init}


def expected(text, key):
    m = re.search(key + r" count (unchanged|[+-]\d+)", text)
    return 0 if m.group(1) == "unchanged" else int(m.group(1))


def tok(s):
    return Counter(s.split())


cmp_rows = []
for m in mut:
    b = base_by_id[m["baseline"]]
    row = mrows[m["id"]]; exp_txt = row[7]; typ = TYPE[m["change"]]
    e = dict(dec=expected(exp_txt, "Decision"), mer=expected(exp_txt, "merge"), fork=expected(exp_txt, "fork"), join=expected(exp_txt, "join"))
    o = dict(dec=m["decision_nodes"] - b["decision_nodes"], mer=m["merge_nodes"] - b["merge_nodes"],
             fork=m["n_fork"] - b["n_fork"], join=m["joins"] - b["joins"], struct=m["n_structures"] - b["n_structures"])
    sim = dmc.skeleton_similarity(b["skeleton"], m["skeleton"])
    tb, tm = tok(b["skeleton"]), tok(m["skeleton"])
    dtok = {k: tm[k] - tb[k] for k in set(tb) | set(tm) if tm[k] != tb[k]}
    # expected skeleton response, stated per change type
    if typ == "ADD_DM":
        exp_skel = "Skeleton gains IF, ELSE, ENDIF (similarity < 1)"
        skel_ok = dtok == {"IF": 1, "ELSE": 1, "ENDIF": 1}
    elif typ == "REMOVE_DM":
        exp_skel = "Skeleton loses IF and ENDIF (and ELSE if the block had one) (similarity < 1)"
        skel_ok = dtok.get("IF") == -1 and dtok.get("ENDIF") == -1 and set(dtok) <= {"IF", "ELSE", "ENDIF"} and dtok.get("ELSE", 0) in (0, -1)
    elif typ == "ADD_FJ":
        exp_skel = "Skeleton unchanged (fork/join is not part of the decision–merge skeleton; similarity = 1)"
        skel_ok = sim == 1.0
    elif typ == "REWIRE":
        exp_skel = ("Decision–merge token counts unchanged except that an ELSE is added when the decision had none; "
                    "token order changes when the swapped branches differ in structure")
        skel_ok = set(dtok) <= {"ELSE"} and dtok.get("ELSE", 0) in (0, 1)
    else:
        exp_skel = "Skeleton identical (similarity = 1)"
        skel_ok = m["skeleton"] == b["skeleton"]
    counts_ok = all(e[k] == o[k] for k in ("dec", "mer", "fork", "join"))
    cons_ok = bool(m["dmc_consistent"]) and bool(b["dmc_consistent"])
    rend_ok = m["renders_ok"] is not False
    allok = counts_ok and skel_ok and cons_ok and rend_ok
    sgn = lambda v: "unchanged" if v == 0 else f"{v:+d}"
    cmp_rows.append([m["id"], m["baseline"], m["change"],
                     f"Decision {sgn(e['dec'])}; merge {sgn(e['mer'])}; fork {sgn(e['fork'])}; join {sgn(e['join'])}",
                     f"Decision nodes {sgn(o['dec'])}; merge nodes {sgn(o['mer'])}; forks {sgn(o['fork'])}; joins {sgn(o['join'])}; decision structures {sgn(o['struct'])}",
                     "Yes" if counts_ok else "NO",
                     exp_skel, b["skeleton"], m["skeleton"], round(sim, 3),
                     ", ".join(f"{k} {v:+d}" for k, v in sorted(dtok.items())) or "none",
                     "Yes" if skel_ok else "NO",
                     f"{'consistent' if b['dmc_consistent'] else 'INCONSISTENT'} → {'consistent' if m['dmc_consistent'] else 'INCONSISTENT'}",
                     config.yn(b["renders_ok"]), config.yn(m["renders_ok"], no="NO: " + str(m["plantuml_message"])),
                     "Yes" if allok else "NO"])

# ------------------------------------------------------------------ cross-tool agreement on the initial sample
xrows = []
for r in init:
    try:
        g, left, _ = core.build_graph(core.parse(r["code"])[0])
        c = Counter(n["type"] for n in g.nodes)
        gd, gm, gf, gj = c["Decision"], c["Merge"], c["Fork"], c["Join"]
        note = []
        if gd != r["decision_nodes"]:
            note.append("decision counts differ")
        if gm != r["merge_nodes"]:
            note.append(f"DMC counts {r['n_merge_terminal']} terminal and {r['n_merge_redundant']} redundant merge(s) "
                        f"(structures whose branches end in stop, or with one live branch), which are not drawn as merge nodes")
        xrows.append([r["id"], r["decision_nodes"], gd, r["merge_nodes"], gm, r["n_fork"], gf, r["joins"], gj,
                      "Yes" if gd == r["decision_nodes"] else "NO", "; ".join(note) or "Counts agree"])
    except core.ParseError as ex:
        xrows.append([r["id"], r["decision_nodes"], "", r["merge_nodes"], "", r["n_fork"], "", r["joins"], "", "n/a",
                      f"Graph pipeline cannot parse ({ex}); DMC flags: {r['warnings']}"])

json.dump(dict(init=[{k: r[k] for k in ["id", "story", "model"] + COLS + ["joins", "renders_ok", "plantuml_message"]} for r in init],
               mut=[{k: r[k] for k in ["id", "baseline", "change"] + COLS + ["joins", "renders_ok", "plantuml_message"]} for r in mut],
               cmp=cmp_rows, x=xrows), open(config.out("1_dmc", "dmc_results.json"), "w"), default=str)
cmp = pd.DataFrame(cmp_rows, columns=["id", "baseline", "change", "exp", "obs", "counts", "expskel", "bskel", "mskel", "sim", "dtok", "skel", "cons", "brend", "mrend", "all"])
print("initial: parse_ok", sum(r["parse_ok"] for r in init), "/", len(init), "consistent", sum(bool(r["dmc_consistent"]) for r in init),
      "renders", sum(r["renders_ok"] is True for r in init))
print("mutants: parse_ok", sum(r["parse_ok"] for r in mut), "consistent", sum(bool(r["dmc_consistent"]) for r in mut), "renders", sum(r["renders_ok"] is True for r in mut))
print(cmp.groupby("change")[["counts", "skel", "all"]].agg(lambda s: f"{(s == 'Yes').sum()}/{len(s)}"))
print(cmp[cmp["all"] != "Yes"][["id", "change", "exp", "obs", "dtok", "cons", "mrend"]].to_string())
print("cross-tool decision agreement:", Counter(x[9] for x in xrows))
