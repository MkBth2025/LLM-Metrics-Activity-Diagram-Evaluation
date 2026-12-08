"""Round 2 (GED): score every baseline-mutant pair with ged_analysis.py (GED-2.0, unmodified) and the cost of the
known edit path. Writes results/2_ged/ged_results.json.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json, re, sys, time
from collections import Counter
import numpy as np
import openpyxl

import ged_analysis as G            # the uploaded script, unmodified
import core

VAR = G.VARIANTS                    # struct, full, full_char
wb = openpyxl.load_workbook(config.out("2_ged", "Mutants_Round2_20Stories.xlsx"))
MROWS = {r[0]: r for r in wb["Mutants"].iter_rows(min_row=2, values_only=True)}
CODES = {r[0]: r for r in wb["PlantUML code"].iter_rows(min_row=2, values_only=True)}
MG = json.load(open(config.out("2_ged", "mutant_graphs.json")))
KIND = {v: k for k, v in __import__("mut2", fromlist=["NAMES"]).NAMES.items()} if False else None

import mut2
KIND = {v: k for k, v in mut2.NAMES.items()}
AB = mut2.AB

# ------------------------------------------------------------------ initial sample: the script's parser
D, REP = config.diagrams()
init = []
for d in [x for x in D if x["set"] == "Sample20"] + [x for x in REP if x["set"] == "Sample20"]:
    bid = f"S{d['num']:03d}-{AB[d['model']]}" + ("-R1" if d.get("id_suffix") else "")
    g, err, warn, notes = G.parse_diagram(d["code"])
    rec = dict(id=bid, parse_ok=g is not None, error=err, warnings=warn, notes=notes)
    if g is not None:
        tc = Counter(g.types)
        rec.update(nodes=g.n, edges=g.m, **{f"n_{t}": tc[t] for t in ("start", "action", "decision", "merge", "loop_entry", "fork", "join", "stop", "terminate", "connector")})
        selfres = G.compare(g, g, seed=0)
        rec["self_ged"] = max(selfres[v]["ged"] for v in VAR)
    try:
        cg, left, _ = core.build_graph(core.parse(d["code"])[0])
        c = Counter(n["type"] for n in cg.nodes)
        rec.update(ours_nodes=len(cg.nodes), ours_edges=len(cg.edges), ours_action=c["Action"], ours_decision=c["Decision"],
                   ours_merge=c["Merge"], ours_final=c["Final"])
    except core.ParseError as ex:
        rec.update(ours_nodes=None, ours_note=str(ex))
    init.append(rec)

# ------------------------------------------------------------------ helpers
def to_ged_graph(gd):
    """Our exported graph -> the script's Graph (types mapped; IDs dropped, order as stored)."""
    tmap = {"Start": "start", "Final": "stop", "Action": "action", "Decision": "decision", "Fork": "fork", "Join": "join"}
    g = G.Graph(); idx = {}
    for n in gd["nodes"]:
        t = tmap.get(n["type"]) or ("loop_entry" if n["label"] in ("loop entry", "repeat start") else "merge")
        idx[n["id"]] = g.add(t, n["label"] if t in ("action", "decision") else "")
    for e in gd["edges"]:
        g.link([(idx[e["src"]], e["guard"])], idx[e["dst"]])
    return g, idx


def known_mapping_text(g, h, kind):
    """Mapping (g node -> h node) that realises the KNOWN edit, from the script's parse order."""
    n, m = g.n, h.n
    if kind in ("IDENT", "RENAME", "ACT_LABEL", "DEC_LABEL"):
        assert n == m and g.types == h.types
        return tuple(range(n))
    sig = lambda x, i: (x.types[i], x.labels[i])
    k = next((i for i in range(min(n, m)) if sig(g, i) != sig(h, i)), min(n, m))
    if kind == "INSERT":
        assert m == n + 1 and h.labels[k] == G.normalize(mut2.INS_ACT)
        return tuple(i if i < k else i + 1 for i in range(n))
    if kind == "REMOVE":
        assert n == m + 1
        return tuple(i if i < k else (-1 if i == k else i - 1) for i in range(n))
    raise ValueError(kind)


def known_costs(g, h, mapping):
    P, Q = G.Prepared(g), G.Prepared(h)
    return {v: G.exact_cost(P, Q, mapping, v, G.node_cost_matrix(P, Q, v)) for v in VAR}


# ------------------------------------------------------------------ pairs
rows = []
t0 = time.time()
for mid, mr in MROWS.items():
    bid, change = mr[1], mr[4]; kind = KIND[change]
    bcode, mcode = CODES[mid][3], CODES[mid][4]
    routes = []
    if kind != "REDIRECT":
        routes.append("A: script parser on PlantUML")
    if kind in ("REDIRECT", "RENAME"):
        routes.append("B: script GED engine on exported graphs")
    for route in routes:
        if route.startswith("A"):
            g, e1, _, _ = G.parse_diagram(bcode); h, e2, _, _ = G.parse_diagram(mcode)
            mapping = known_mapping_text(g, h, kind)
        else:
            bg, _ = mut2.graph_of(bcode)
            g, gi = to_ged_graph(bg); h, hi = to_ged_graph(MG[mid]["graph"])
            if kind == "REDIRECT":
                mapping = tuple(hi[nid] for nid in sorted(gi, key=gi.get))          # IDs preserved
            else:                                                                   # RENAME: (old ID -> new ID) recovered
                nb = {n["id"]: (n["type"], n["label"]) for n in bg["nodes"]}       # by exact label-graph identity:
                mapping = None                                                      # expected cost is 0 by construction
        res = G.compare(g, h, seed=int(mid[1:4]) * 7 + len(mid))
        kc = known_costs(g, h, mapping) if mapping is not None else {v: 0.0 for v in VAR}
        denom = g.n + h.n + g.m + h.m
        rec = dict(mutant=mid, baseline=bid, change=change, kind=kind, route=route, n=(g.n, h.n), m=(g.m, h.m), denom=denom)
        for v in VAR:
            r = res[v]
            cert = bool(r["ged"] - r["ged_lb"] <= 1e-4 * max(1.0, r["ged"]) + 1e-6)     # same tolerance as the script
            rec[v] = dict(ged=r["ged"], lb=float(r["ged_lb"]), certified=cert, identity=r["identity"], sim=r["sim"],
                          known=kc[v], sim_known=1 - kc[v] / denom if denom else 1.0, milp=r["milp"])
        rows.append(rec)
print(f"pairs scored: {len(rows)} in {time.time() - t0:.0f}s")
json.dump(dict(init=init, rows=rows), open(config.out("2_ged", "ged_results.json"), "w"), default=lambda o: o.item() if hasattr(o, "item") else str(o))
