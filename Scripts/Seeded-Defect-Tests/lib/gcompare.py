"""ID-independent comparison of labelled directed graphs (activity-diagram graphs).

Edit cost model (uniform, unit costs):
  node insertion 1, node deletion 1, node relabel 1 (same type, different label),
  edge insertion 1, edge deletion 1, edge guard relabel 1.
  Substituting a node by a node of another type is not allowed (= deletion + insertion).
An edit path is induced by a node mapping; the reported cost is the cheapest induced cost
found by bipartite (Hungarian) matching of nodes with a neighbourhood term (Riesen & Bunke),
followed by pairwise-swap local search. It is an upper bound on the exact graph edit
distance; a simple lower bound is reported alongside.
Node IDs are never used for matching.
"""
from collections import Counter, defaultdict
import numpy as np
from scipy.optimize import linear_sum_assignment

BIG = 1e6


def _lab(n, labelled):
    return (n["type"], n["label"] if labelled and n["type"] not in ("Merge", "Fork", "Join") else "")


def induced_cost(g1, g2, f, labelled=True, detail=False):
    """f: dict index_in_g1 -> index_in_g2 (injective). Returns cost (and breakdown)."""
    N1, N2 = g1["nodes"], g2["nodes"]
    d = Counter()
    for i, n in enumerate(N1):
        if i in f:
            a, b = _lab(n, labelled), _lab(N2[f[i]], labelled)
            if a[0] != b[0]:
                d["node_type_mismatch"] += 2
            elif a != b:
                d["node_relabel"] += 1
        else:
            d["node_deletion"] += 1
    img = set(f.values())
    d["node_insertion"] += sum(1 for j in range(len(N2)) if j not in img)
    idx1 = {n["id"]: i for i, n in enumerate(N1)}; idx2 = {n["id"]: j for j, n in enumerate(N2)}
    e2 = defaultdict(list)
    for e in g2["edges"]:
        e2[(idx2[e["src"]], idx2[e["dst"]])].append(e["guard"] if labelled else "")
    pend = []
    for e in g1["edges"]:
        u, v = idx1[e["src"]], idx1[e["dst"]]
        g = e["guard"] if labelled else ""
        if u in f and v in f and g in e2.get((f[u], f[v]), []):
            e2[(f[u], f[v])].remove(g)
        else:
            pend.append((u, v, g))
    for u, v, g in pend:
        key = (f.get(u), f.get(v))
        if u in f and v in f and e2.get(key):
            e2[key].pop(); d["edge_relabel"] += 1
        else:
            d["edge_deletion"] += 1
    d["edge_insertion"] += sum(len(x) for x in e2.values())
    total = sum(d.values())
    return (total, dict(d)) if detail else total


def _incident(g, labelled):
    idx = {n["id"]: i for i, n in enumerate(g["nodes"])}
    inc = [Counter() for _ in g["nodes"]]
    for e in g["edges"]:
        u, v = idx[e["src"]], idx[e["dst"]]
        gd = e["guard"] if labelled else ""
        inc[u][("out", gd, _lab(g["nodes"][v], labelled))] += 1
        inc[v][("in", gd, _lab(g["nodes"][u], labelled))] += 1
    return inc


def wl_colours(g, labelled, rounds=4, tags=None):
    """Weisfeiler-Lehman refinement on (type,label) + guarded in/out neighbourhoods (ID-free).
    tags: optional {node index: tag} used to individualise nodes (individualisation-refinement)."""
    idx = {n["id"]: i for i, n in enumerate(g["nodes"])}
    tags = tags or {}
    col = [repr((_lab(n, labelled), tags.get(i))) for i, n in enumerate(g["nodes"])]
    hist = [list(col)]
    for _ in range(rounds):
        nb = [[] for _ in col]
        for e in g["edges"]:
            u, v = idx[e["src"]], idx[e["dst"]]; gd = e["guard"] if labelled else ""
            nb[u].append(("o", gd, col[v])); nb[v].append(("i", gd, col[u]))
        col = [repr((col[i], tuple(sorted(nb[i])))) for i in range(len(col))]
        hist.append(list(col))
    return hist


def best_mapping(g1, g2, labelled=True, init=None, max_indiv=12):
    """Hungarian matching + local search, refined by individualisation of ambiguous nodes:
    an ambiguous node of g1 is fixed in turn to each candidate of its WL class in g2, the
    colours are refined, and the cheapest resulting mapping is kept."""
    best, bc = _one_mapping(g1, g2, labelled, init, {}, {})
    t1, t2 = {}, {}
    lb = lower_bound(g1, g2, labelled)
    for k in range(max_indiv):
        if bc <= lb:
            break
        W1 = wl_colours(g1, labelled, tags=t1)[-1]; W2 = wl_colours(g2, labelled, tags=t2)[-1]
        cls = Counter(W1)
        amb = [i for i in range(len(g1["nodes"])) if cls[W1[i]] > 1 and i not in t1]
        if not amb:
            break
        i = amb[0]
        cands = [j for j in range(len(g2["nodes"])) if W2[j] == W1[i] and j not in t2.keys()][:8] or \
                ([best[i]] if i in best else [])
        trial = None
        for j in cands:
            a, b = dict(t1), dict(t2); a[i] = b[j] = f"ind{k}"
            f, c = _one_mapping(g1, g2, labelled, best, a, b)
            if trial is None or c < trial[1]:
                trial = (f, c, a, b)
        if trial is None:
            break
        t1, t2 = trial[2], trial[3]
        if trial[1] < bc:
            best, bc = trial[0], trial[1]
    return best, bc


def _one_mapping(g1, g2, labelled, init, t1, t2):
    N1, N2 = g1["nodes"], g2["nodes"]; n, m = len(N1), len(N2)
    I1, I2 = _incident(g1, labelled), _incident(g2, labelled)
    W1, W2 = wl_colours(g1, labelled, tags=t1), wl_colours(g2, labelled, tags=t2)
    C = np.full((n + m, n + m), BIG)
    for i in range(n):
        a = _lab(N1[i], labelled)
        for j in range(m):
            b = _lab(N2[j], labelled)
            if a[0] != b[0]:
                continue
            common = sum((I1[i] & I2[j]).values())
            C[i, j] = (a != b) + (sum(I1[i].values()) + sum(I2[j].values()) - 2 * common) / 2
            C[i, j] += 0.01 * sum(W1[k][i] != W2[k][j] for k in range(1, len(W1)))   # tie-breaker only
        C[i, m + i] = 1 + sum(I1[i].values()) / 2
    for j in range(m):
        C[n + j, j] = 1 + sum(I2[j].values()) / 2
    C[n:, m:] = 0
    r, c = linear_sum_assignment(C)
    f = {i: j for i, j in zip(r, c) if i < n and j < m}
    cands = [f]
    if init is not None:
        cands.append(dict(init))
    best, bc = None, None
    for f0 in cands:
        f1, c1 = _local_search(g1, g2, dict(f0), labelled)
        if bc is None or c1 < bc:
            best, bc = f1, c1
    return best, bc


def _local_search(g1, g2, f, labelled):
    cur = induced_cost(g1, g2, f, labelled)
    N1, N2 = g1["nodes"], g2["nodes"]
    improved = True
    while improved and cur > 0:
        improved = False
        keys = list(range(len(N1)))
        for a in keys:
            for b in keys:
                if b <= a or N1[a]["type"] != N1[b]["type"]:
                    continue
                fa, fb = f.get(a), f.get(b)
                if fa == fb:
                    continue
                g = dict(f)
                for k, val in ((a, fb), (b, fa)):
                    if val is None:
                        g.pop(k, None)
                    else:
                        g[k] = val
                c = induced_cost(g1, g2, g, labelled)
                if c < cur:
                    f, cur, improved = g, c, True
        # try remapping a node to an unused node of the same type
        used = set(f.values())
        for a in keys:
            for j in range(len(N2)):
                if j in used or N2[j]["type"] != N1[a]["type"]:
                    continue
                g = dict(f); g[a] = j
                c = induced_cost(g1, g2, g, labelled)
                if c < cur:
                    f, cur, improved = g, c, True
                    used = set(f.values())
    return f, cur


def lower_bound(g1, g2, labelled=True):
    a = Counter(_lab(n, labelled) for n in g1["nodes"]); b = Counter(_lab(n, labelled) for n in g2["nodes"])
    nodes = max(len(g1["nodes"]), len(g2["nodes"])) - sum((a & b).values())
    return nodes + abs(len(g1["edges"]) - len(g2["edges"]))


def triples(g, labelled=True):
    lab = {n["id"]: _lab(n, labelled) for n in g["nodes"]}
    return Counter((lab[e["src"]], lab[e["dst"]], e["guard"] if labelled else "") for e in g["edges"])


def jaccard(a, b):
    u = sum((a | b).values())
    return 1.0 if u == 0 else sum((a & b).values()) / u


def compare(g1, g2):
    fL, cL = best_mapping(g1, g2, True)
    costL, brk = induced_cost(g1, g2, fL, True, detail=True)
    fU, cU = best_mapping(g1, g2, False, init=fL)
    size = len(g1["nodes"]) + len(g2["nodes"]) + len(g1["edges"]) + len(g2["edges"])
    id_edges = lambda g: Counter((e["src"], e["dst"], e["guard"]) for e in g["edges"])
    return dict(
        ged_labelled=costL, ged_unlabelled=cU, breakdown=brk,
        lb_labelled=lower_bound(g1, g2, True), lb_unlabelled=lower_bound(g1, g2, False),
        sim_labelled=1 - costL / size if size else 1.0, sim_unlabelled=1 - cU / size if size else 1.0,
        node_label_jaccard=jaccard(Counter(_lab(n, True) for n in g1["nodes"]), Counter(_lab(n, True) for n in g2["nodes"])),
        edge_label_jaccard=jaccard(triples(g1), triples(g2)),
        id_edge_overlap=jaccard(id_edges(g1), id_edges(g2)),
        n_nodes=(len(g1["nodes"]), len(g2["nodes"])), n_edges=(len(g1["edges"]), len(g2["edges"])))
