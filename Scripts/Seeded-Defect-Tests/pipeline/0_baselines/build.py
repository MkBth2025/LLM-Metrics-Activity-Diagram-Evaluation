"""Step 0b: build the baseline tables for the 20-story sample (100 diagrams + repaired copy) and the 5 fork/join stories:
requirement inventory, reviewed coverage with exact labels, control nodes, node/edge lists with stable IDs,
forward/backward reachability and Petri-net soundness. Writes results/0_baselines/tables.json.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json, re
from collections import defaultdict, Counter
import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter
import core
from reqs import R
from coverage import COV, SUPPORT

D, REP = config.diagrams()
AB = {"ChatGPT": "GPT", "Claude": "CLA", "DeepSeek": "DSK", "Gemini": "GEM", "Grok": "GRK"}
RENDER_FAIL = {"S095-GRK": "'repeat while' without matching 'repeat' (PlantUML: syntax error, line 30)",
               "F118-DSK": "'backward:' outside a repeat loop (PlantUML: syntax error, line 12)"}


def did(d):
    return ("S" if d["set"] == "Sample20" else "F") + f"{d['num']:03d}-{AB[d['model']]}" + ("-R1" if d.get("id_suffix") else "")


recs = []
for d in D + REP:
    r = dict(d); r["id"] = did(d); r["repaired"] = bool(d.get("id_suffix"))
    try:
        ast, warn = core.parse(d["code"])
        g, left, w2 = core.build_graph(ast)
        r.update(ok=True, g=g, left=left, warn=warn + w2)
        r["reach"] = core.reachability(g)
        r["net"] = core.to_petri(g, left)
        r["pa"] = core.analyse_petri(r["net"])
    except core.ParseError as e:
        r.update(ok=False, err=str(e))
    recs.append(r)
byid = {r["id"]: r for r in recs}

# --------------------------------------------------------------- coverage resolution
cov_rows, problems = [], []
resolved = {}
for r in recs:
    reqs = R[r["num"]]["items"]
    for rid, typ, txt, basis, _ in reqs:
        if not r["ok"]:
            cov_rows.append([r["id"], r["num"], rid, typ, txt, "Not assessed", "", "", "",
                             f"Original does not parse ({RENDER_FAIL[r['id']]}); coverage assessed on repaired copy {r['id']}-R1."])
            continue
        st, labels, note = COV[(r["id"], rid)]
        ids, kinds = [], set()
        for lab in labels:
            hits = [n for n in r["g"].nodes if n["label"] == lab]
            if not hits:
                problems.append((r["id"], rid, lab))
            for n in hits:
                ids.append(n["id"]); kinds.add(n["type"])
        carried = " + ".join(sorted(kinds)) if kinds else "—"
        if typ == "Condition" and st == "Covered" and kinds == {"Action"}:
            st_out = "Covered (trigger action, not a decision)"
        else:
            st_out = st
        resolved[(r["id"], rid)] = (st, ids)
        cov_rows.append([r["id"], r["num"], rid, typ, txt, st_out, carried, ", ".join(f"{r['id']}.{i}" for i in ids),
                         " | ".join(labels) if labels else "—", note])
assert not problems, problems

# --------------------------------------------------------------- decisions
dec_rows = []
for r in recs:
    if not r["ok"]:
        continue
    cond_labels = {}
    for rid, typ, *_ in R[r["num"]]["items"]:
        if typ == "Condition" and (r["id"], rid) in COV:
            for lab in COV[(r["id"], rid)][1]:
                cond_labels.setdefault(lab, []).append(rid)
    for n in r["g"].nodes:
        if n["type"] != "Decision":
            continue
        if n["label"] in cond_labels:
            cls = "Represents required condition " + "/".join(cond_labels[n["label"]])
        elif (r["id"], n["label"]) in SUPPORT:
            cls = f"Generated — implements a check implied by {SUPPORT[(r['id'], n['label'])]} (not a story condition)"
        else:
            cls = "Generated — not required by the story"
        dec_rows.append([r["id"], f"{r['id']}.{n['id']}", n["label"], cls])

# --------------------------------------------------------------- removal targets
rem_rows = []
for r in recs:
    prim = R[r["num"]]["primary"]
    acts = [x for x in R[r["num"]]["items"] if x[1] == "Action"]
    if not r["ok"]:
        rem_rows.append([r["id"], prim, "Not assessable", "—", "", "",
                         f"Original does not parse, so it cannot serve as a baseline. Use the documented repaired copy {r['id']}-R1."])
        continue
    st, ids = resolved[(r["id"], prim)]
    if st == "Covered":
        labs = COV[(r["id"], prim)][1]
        rem_rows.append([r["id"], prim, st, prim, ", ".join(f"{r['id']}.{i}" for i in ids), " | ".join(labs),
                         "Planned target is covered; remove every node carrying it."])
        continue
    alt = [a for a in acts if a[0] != prim and resolved[(r["id"], a[0])][0] == "Covered"]
    if alt:
        a = alt[0][0]; st2, ids2 = resolved[(r["id"], a)]
        rem_rows.append([r["id"], prim, st, a, ", ".join(f"{r['id']}.{i}" for i in ids2), " | ".join(COV[(r['id'], a)][1]),
                         f"Planned target {prim} is {st.lower()} in this diagram, so its removal cannot be tested here; using covered action {a} instead."])
    else:
        others = [x["id"] for x in recs if x["num"] == r["num"] and x["id"] != r["id"] and x["ok"]
                  and resolved.get((x["id"], prim), ("",))[0] == "Covered"]
        rem_rows.append([r["id"], prim, st, "None in this diagram", "", "",
                         f"No required action is covered in this diagram, so it is not used as a removal baseline. "
                         f"Removal of {prim} for story #{r['num']} is tested on other baselines: {', '.join(others)}."])

# --------------------------------------------------------------- structure / petri
struct_rows, node_rows, edge_rows, petri_rows, trans_rows = [], [], [], [], []
for r in recs:
    if not r["ok"]:
        struct_rows.append([r["id"]] + [""] * 12 + [f"Does not parse: {RENDER_FAIL[r['id']]}. See {r['id']}-R1."])
        petri_rows.append([r["id"]] + [""] * 12 + [f"No net: diagram does not parse. See {r['id']}-R1."])
        continue
    g = r["g"]; c = Counter(n["type"] for n in g.nodes)
    un, nf, sinks = r["reach"]
    pref = lambda xs: ", ".join(f"{r['id']}.{x}" for x in xs) if xs else "None"
    notes = list(r["warn"])
    if r["left"]:
        notes.append("Flow(s) still open at @enduml from " + ", ".join(f"{r['id']}.{n}" for n, _ in r["left"]) + " (no final node)")
    struct_rows.append([r["id"], len(g.nodes), c["Start"], c["Action"], c["Decision"], c["Merge"], c["Fork"], c["Join"], c["Final"],
                        len(g.edges), pref(un), pref(nf), pref(sinks + [n for n, _ in r["left"] if n not in sinks]), "; ".join(notes)])
    for n in g.nodes:
        node_rows.append([r["id"], f"{r['id']}.{n['id']}", n["type"], n["label"] if n["type"] not in ("Merge", "Fork", "Join") else (n["label"] or "")])
    for e in g.edges:
        edge_rows.append([r["id"], f"{r['id']}.{e['id']}", f"{r['id']}.{e['src']}", f"{r['id']}.{e['dst']}", e["guard"]])
    pa, net = r["pa"], r["net"]
    for t in net["transitions"]:
        trans_rows.append([r["id"], t["id"], f"{r['id']}.{t['node']}", ", ".join(t["pre"]), ", ".join(t["post"])])
    # covered required items executable on a completing run
    ok_items, bad_items = [], []
    for rid, typ, *_ in R[r["num"]]["items"]:
        st, ids = resolved[(r["id"], rid)]
        if st != "Covered":
            continue
        (ok_items if any(i in pa["nodes_on_completing_runs"] for i in ids) else bad_items).append(rid)
    outcome = []
    for fn in [n["id"] for n in g.nodes if n["type"] == "Final"]:
        preds = [g.node(e["src"]) for e in g.edges if e["dst"] == fn]
        outcome.append(f"{r['id']}.{fn} ← " + "; ".join(p["label"] or p["type"] for p in preds))
    remarks = []
    if not pa["proper_completion"]:
        remarks.append("Improper completion, e.g. " + "; ".join(pa["improper_examples"]))
    if pa["n_deadlocks"]:
        remarks.append("Dead markings: " + "; ".join(pa["deadlocks"]))
    if r["left"]:
        remarks.append("Open flows at @enduml are modelled as dead-end places (stuck_*)")
    if c["Fork"] and any(x["type"] == "Final" for x in g.nodes):
        remarks.append("Classical WF-net mapping: stop/end are treated as flow ends into place o; under UML activity-final semantics a stop would also terminate any other running branch.")
    petri_rows.append([r["id"], pa["places"], pa["transitions"], pa["states"], "Yes" if pa["safe"] else ("No" if not pa["unbounded"] else "Unbounded (cap)"),
                       "Yes" if pa["option_to_complete"] else "No", "Yes" if pa["proper_completion"] else "No",
                       ", ".join(pa["dead_transitions"]) or "None", pa["n_deadlocks"], "Yes" if pa["sound"] else "No",
                       "\n".join(outcome) or "None (no final node)",
                       ", ".join(ok_items) or "—", ", ".join(bad_items) or "None", "; ".join(remarks)])

# --------------------------------------------------------------- node-type paths (fork/join stories)
path_rows, story_paths = [], defaultdict(lambda: defaultdict(set))
for r in recs:
    if r["set"] != "ForkJoin5" or not r["ok"]:
        continue
    ps, cnt, capped = core.node_type_paths(r["g"])
    for k, p in enumerate(sorted(ps, key=lambda x: (len(x), x)), 1):
        s = core.compress(p)
        path_rows.append([r["num"], r["id"], k, s, len(p), "Yes" if any(t in ("Fork", "Join") for t in p) else "No"])
        story_paths[r["num"]][s].add(r["id"])
    path_rows.append([r["num"], r["id"], "", f"({len(ps)} unique node-type paths from {cnt} edge-simple paths{'; capped' if capped else ''})", "", ""])
story_rows = []
for num in sorted(story_paths):
    for k, (s, ids) in enumerate(sorted(story_paths[num].items(), key=lambda x: (x[0].count('→'), x[0])), 1):
        story_rows.append([num, k, s, len(ids), ", ".join(sorted(ids)), "Yes" if ("Fork" in s or "Join" in s) else "No"])

# --------------------------------------------------------------- inventory
inv_rows = []
for r in recs:
    base = r["id"].replace("-R1", "")
    if r["repaired"]:
        st = f"Documented repaired copy of {base}; valid baseline"
        rend = "Renders (verified)"
    elif r["id"] in RENDER_FAIL:
        st = f"Invalid baseline (does not render); replaced by {r['id']}-R1"
        rend = "Fails: " + RENDER_FAIL[r["id"]]
    else:
        st, rend = "Valid baseline", "Renders"
    inv_rows.append([r["id"], "Sample 20 (conditions / no conditions)" if r["set"] == "Sample20" else "Fork/join sample 5",
                     r["num"], r["story"], r["model"], r["file"], "Reordered", r["row"], "B (T 0.0)",
                     r["gen"] + (" + repair" if r["repaired"] else ""),
                     {"Yes": "Yes", "No": "No"}.get(r.get("cond"), "n/a"), rend, st])

req_rows = []
for num in sorted(R, key=lambda n: (n not in {r['num'] for r in recs if r['set']=='Sample20'}, n)):
    story = next(r["story"] for r in recs if r["num"] == num)
    conds = [x for x in R[num]["items"] if x[1] == "Condition"]
    for rid, typ, txt, basis, _ in R[num]["items"]:
        req_rows.append([num, story, rid, typ, txt, basis, "Yes" if rid == R[num]["primary"] else ""])
    if not conds:
        req_rows.append([num, story, "—", "Condition", "None stated by the story (any decision in its diagrams is generated)", "—", ""])

rep_rows = [[f"{r['id']}", r["id"].replace("-R1", ""), RENDER_FAIL[r["id"].replace("-R1", "")], r["repair"], r["code"],
             "Yes", "Yes" if r["pa"]["sound"] else "No"] for r in recs if r["repaired"]]

json.dump(dict(inv=inv_rows, req=req_rows, cov=cov_rows, dec=dec_rows, struct=struct_rows, nodes=node_rows, edges=edge_rows,
               petri=petri_rows, trans=trans_rows, rem=rem_rows, rep=rep_rows, paths=path_rows, spaths=story_rows),
          open(config.out("0_baselines", "tables.json"), "w"), default=str)
print({k: len(v) for k, v in dict(inv=inv_rows, cov=cov_rows, dec=dec_rows, nodes=node_rows, edges=edge_rows, petri=petri_rows,
                                   trans=trans_rows, rem=rem_rows, paths=path_rows, spaths=story_rows).items()})
