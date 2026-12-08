"""Round 3 (TJS): run tjs_analysis.py (TJS-2.0, unmodified) on every pair and derive the implementation-level
expectation. Writes results/3_tjs/tjs2_results.json.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json, sys, re, copy, difflib
import numpy as np
import openpyxl

T = config.load_metric("tjs_analysis")               # TJS-2.0, unmodified
T.load_ged_module(config.metric("ged_analysis"))
G = T.G
import mut2, mut3

BUD = dict(max_states=300_000, max_traces=20_000)  # the script's defaults
LOOP = 2
wb = openpyxl.load_workbook(config.out("3_tjs", "Mutants_Round3_20Stories.xlsx"))
H = [c.value for c in wb["Mutants"][1]]
MR = {r[0]: dict(zip(H, r)) for r in wb["Mutants"].iter_rows(min_row=2, values_only=True)}
CODES = {r[0]: r for r in wb["PlantUML code"].iter_rows(min_row=2, values_only=True)}
KIND = {v: k for k, v in mut3.NAMES.items()}


def parse(code):
    g, err, _, _ = G.parse_diagram(code)
    assert g is not None, err
    return g


def nth(g, typ, k):
    return [i for i, t in enumerate(g.types) if t == typ][k]


def ipdom(g, d):
    succ = {i: [] for i in range(g.n)}
    for u, v, _ in g.edges:
        succ[u].append(v)
    sinks = {i for i in range(g.n) if not succ[i]}
    order, seen, q = [], {d}, [d]
    while q:
        x = q.pop(0)
        for y in succ[x]:
            if y not in seen:
                seen.add(y); order.append(y); q.append(y)
    def ok(c):
        st, vis = [d], {d}
        while st:
            x = st.pop()
            if x in sinks:
                return True
            for y in succ[x]:
                if y != c and y not in vis:
                    vis.add(y); st.append(y)
        return False
    return next((c for c in order if not ok(c)), None)


def action_index(lines, ln):
    return next(k for k, (a, e, _) in enumerate(mut2.action_lines(lines)) if a <= ln <= e)


def expected_graph(kind, bcode, mcode, gb):
    """Apply the KNOWN edit to the script's own parse of the baseline (graph-level, before scoring the mutant)."""
    g = copy.deepcopy(gb); bl, ml = bcode.split("\n"), mcode.split("\n")
    ops = [o for o in difflib.SequenceMatcher(a=bl, b=ml, autojunk=False).get_opcodes() if o[0] != "equal"]
    if kind == "INS_TRUNK":
        (_, i1, _, _, _), = ops
        a = nth(g, "action", action_index(bl, i1 - 1)); x = g.add("action", mut3.INS)
        g.edges = [(u, x if u == a else v, l) for u, v, l in g.edges] + [(x, next(v for u, v, _ in gb.edges if u == a), "")]
        return g, f"new action after script node {a}"
    if kind == "LABELS":
        # one action and one decision relabelled (decision labels are silent in traces)
        acts = mut2.action_lines(bl)
        for tag, i1, i2, j1, j2 in ops:
            for ln in range(i1, i2):
                if bl[ln].strip().startswith(":"):
                    a = nth(g, "action", action_index(bl, ln)); g.labels[a] = G.normalize(mut2.NEW_ACT)
                elif re.match(r"^\s*(if|elseif|while|repeat while)\b", bl[ln], re.I):
                    k = mut2.decision_lines(bl).index(ln); d = nth(g, "decision", k); g.labels[d] = G.normalize(mut2.NEW_DEC)
        return g, "labels replaced"
    if kind in ("ADD_NEW", "ADD_DUP"):
        s0 = ops[0][1]; d = nth(g, "decision", mut2.decision_lines(bl).index(s0)); m = ipdom(g, d)
        assert g.types[m] == "merge"
        ci = max(i for i, l in enumerate(ml) if re.match(r"^\s*case \((Other|Alternative)\)", l))
        ce = next(i for i in range(ci, len(ml)) if ml[i].strip().lower() == "endswitch")
        cur = [d]
        for item in mut3.body_types([l.strip() for l in ml[ci + 1:ce]]):
            if item[0] == "Action":
                n = g.add("action", item[1]); g.edges += [(u, n, "") for u in cur]; cur = [n]
            else:
                dd = g.add("decision", item[1]); g.edges += [(u, dd, "") for u in cur]
                a = g.add("action", item[2]); mm = g.add("merge")
                g.edges += [(dd, a, ""), (a, mm, ""), (dd, mm, "")]; cur = [mm]
        g.edges += [(u, m, "") for u in cur]
        return g, f"branch from script decision {d} to merge {m}"
    if kind == "REMOVE_UNIQUE":
        (_, i1, i2, _, _), = [o for o in ops if o[0] == "delete"]
        blk = next(b for b in mut3.if_blocks(bl) if b["else_"] == i1)
        d = nth(g, "decision", mut2.decision_lines(bl).index(blk["start"])); m = ipdom(g, d)
        chain = {nth(g, "action", action_index(bl, ln)) for ln in range(i1 + 1, i2) if bl[ln].strip().startswith(":")}
        keep = [i for i in range(g.n) if i not in chain]; remap = {o: k for k, o in enumerate(keep)}
        edges = [(u, v, l) for u, v, l in g.edges if u not in chain and v not in chain] + [(d, m, "")]
        g.types = [g.types[i] for i in keep]; g.labels = [g.labels[i] for i in keep]; g.lanes = [g.lanes[i] for i in keep]
        g.edges = [(remap[u], remap[v], l) for u, v, l in edges]
        return g, f"else-branch nodes {sorted(chain)} removed; edge {d}→{m} added"
    raise ValueError(kind)


def score(g, h):
    r, err = T.score_pair(g, h, LOOP, BUD, {})
    assert r is not None, err
    return r


# ------------------------------------------------------------------ initial sample
D, REP = config.diagrams()
AB = {"ChatGPT": "GPT", "Claude": "CLA", "DeepSeek": "DSK", "Gemini": "GEM", "Grok": "GRK"}
init = []
for d in [x for x in D if x["set"] == "Sample20"] + [x for x in REP if x["set"] == "Sample20"]:
    bid = f"S{d['num']:03d}-{AB[d['model']]}" + ("-R1" if d.get("id_suffix") else "")
    g = parse(d["code"]); r = score(g, parse(d["code"]))
    init.append(dict(id=bid, n_traces=r["n_traces_1"], loop_bound=r["loop_bound_used"], deadlocks=r["deadlocks"],
                     self={k: r[k] for k in T.MEASURES}))

# ------------------------------------------------------------------ mutants
rows = []
for mid, m in MR.items():
    kind = KIND[m["Change"]]; bcode, mcode = CODES[mid][3], CODES[mid][4]
    gb, gm = parse(bcode), parse(mcode)
    eg, how = expected_graph(kind, bcode, mcode, gb)
    exp = score(gb, eg); obs = score(gb, gm)
    exact = all((np.isnan(exp[k]) and np.isnan(obs[k])) or abs(exp[k] - obs[k]) < 1e-9 for k in T.MEASURES) and \
        exp["n_traces_2"] == obs["n_traces_2"]
    # qualitative expectations, stated per change type for this label-aware measure
    q = {"INS_TRUNK": obs["strict"] == 0 and obs["soft_bigram"] < 1 and obs["labelfree_trace"] < 1,
         "LABELS": obs["labelfree_trace"] == 1 and obs["strict"] < 1,
         "ADD_DUP": obs["labelfree_trace"] == 1 and obs["strict"] < 1,
         "ADD_NEW": obs["strict"] < 1 and obs["labelfree_trace"] < 1,
         "REMOVE_UNIQUE": obs["strict"] < 1 and obs["labelfree_trace"] < 1}[kind]
    rows.append(dict(mid=mid, base=m["Baseline"], change=m["Change"], kind=kind, how=how, r3_tjs=m["Observed TJS"],
                     exp={k: exp[k] for k in T.MEASURES}, obs={k: obs[k] for k in T.MEASURES},
                     t1=obs["n_traces_1"], t2e=exp["n_traces_2"], t2o=obs["n_traces_2"], L=obs["loop_bound_used"],
                     exact=bool(exact), qual=bool(q)))
json.dump(dict(init=init, rows=rows), open(config.out("3_tjs", "tjs2_results.json"), "w"), default=float)
print("initial:", len(init), "self-comparison all measures = 1:", all(all(v == 1 for v in x["self"].values()) for x in init),
      "loop bound reduced:", [x["id"] for x in init if x["loop_bound"] < LOOP])
for k in mut3.TYPES:
    s = [r for r in rows if r["kind"] == k]
    rng = lambda key: f"{min(r['obs'][key] for r in s):.3f}–{max(r['obs'][key] for r in s):.3f}"
    print(f"{k:14s} n={len(s)} exact {sum(r['exact'] for r in s)} qual {sum(r['qual'] for r in s)} | soft_bigram {rng('soft_bigram')} exact_bigram {rng('exact_bigram')} "
          f"strict {rng('strict')} soft_trace {rng('soft_trace')} labelfree {rng('labelfree_trace')}")
for r in rows:
    if not (r["exact"] and r["qual"]):
        print("MISS", r["mid"], r["kind"], r["exp"], r["obs"], r["t2e"], r["t2o"])
