import json, random, re, copy, os, subprocess, sys
from collections import Counter
import core, gcompare
from reqs import R
from coverage import COV
import config  # noqa: F401  (puts metrics/ on sys.path)
import dmc_analysis as dmc

SEED = 707107
TYPES = ["IDENT", "ACT_LABEL", "DEC_LABEL", "INSERT", "REMOVE", "REDIRECT", "RENAME"]
NAMES = {"IDENT": "Compare the baseline with an identical copy",
         "ACT_LABEL": "Replace one action label with clearly different text, preserving structure",
         "DEC_LABEL": "Replace one decision label, preserving structure",
         "INSERT": "Insert one action into a sequence, reconnecting the flow",
         "REMOVE": "Remove one action and reconnect its predecessor to its successor",
         "REDIRECT": "Change a directed connection while preserving nodes and labels",
         "RENAME": "Rename internal node IDs without changing the labelled graph"}
NEW_ACT = "Archive unrelated maintenance record"
NEW_DEC = "Is it a public holiday?"
INS_ACT = "Record intermediate checkpoint"
AB = {"ChatGPT": "GPT", "Claude": "CLA", "DeepSeek": "DSK", "Gemini": "GEM", "Grok": "GRK"}


def graph_of(code):
    g, left, _ = core.build_graph(core.parse(code)[0])
    return dict(nodes=[dict(n) for n in g.nodes], edges=[dict(e) for e in g.edges]), left


def as_core(gd):
    g = core.Graph(); g.nodes = [dict(n) for n in gd["nodes"]]; g.edges = [dict(e) for e in gd["edges"]]; return g


def behaviour(gd, left=()):
    g = as_core(gd); un, nf, sk = core.reachability(g); pa = core.analyse_petri(core.to_petri(g, left))
    return dict(unreachable=len(un), no_final=len(nf), sound=pa["sound"])


# ------------------------------------------------------------------ text helpers
def action_lines(lines):
    """Start/end line of every action statement (':' and 'backward:'), in document order."""
    out, i, in_note = [], 0, False
    while i < len(lines):
        t = lines[i].strip(); low = t.lower()
        if in_note:
            in_note = not low.startswith("end note"); i += 1; continue
        if re.match(r"^note\b", low) and ":" not in t:
            in_note = True; i += 1; continue
        if t.startswith(":") or low.startswith("backward"):
            j = i
            while not lines[j].rstrip().endswith(core.ACTION_END) and j + 1 < len(lines):
                j += 1
            out.append((i, j, low.startswith("backward"))); i = j + 1; continue
        i += 1
    return out


def decision_lines(lines):
    out = []
    for i, l in enumerate(lines):
        low = l.strip().lower()
        if re.match(r"^(if|elseif|while)\s*\(", low) or low.startswith("repeat while"):
            out.append(i)
    return out


def raw_cond(line):
    t = line.strip()
    for pat in (r"^if\s*\((.*)\)\s*then\s*(\(.*\))?\s*$", r"^if\s*\((.*)\)\s*$", r"^elseif\s*\((.*?)\)\s*(?:then\s*(\(.*\))?)?\s*$",
                r"^while\s*\((.*?)\)\s*(?:is\s*(\(.*\)))?\s*$", r"^repeat while\s*\((.*?)\)"):
        m = re.match(pat, t, re.I)
        if m:
            return m.group(1)
    return None


# ------------------------------------------------------------------ expectations from the known edit
def apply_to_multisets(g, edit):
    """Apply the specified edit to baseline label multisets -> expected node/edge label multisets."""
    lab = {n["id"]: gcompare._lab(n, True) for n in g["nodes"]}
    nodes = Counter(lab.values()); tr = gcompare.triples(g)
    k, p = edit["kind"], edit
    if k in ("ACT_LABEL", "DEC_LABEL"):
        old = lab[p["node"]]; new = (old[0], p["new"])
        nodes[old] -= 1; nodes[new] += 1
        for e in g["edges"]:
            if p["node"] in (e["src"], e["dst"]):
                a, b = lab[e["src"]], lab[e["dst"]]
                tr[(a, b, e["guard"])] -= 1
                tr[(new if e["src"] == p["node"] else a, new if e["dst"] == p["node"] else b, e["guard"])] += 1
    elif k == "INSERT":
        X = ("Action", INS_ACT); nodes[X] += 1
        a, b, gd = lab[p["pred"]], lab[p["succ"]], p["guard"]
        tr[(a, b, gd)] -= 1; tr[(a, X, gd)] += 1; tr[(X, b, "")] += 1
    elif k == "REMOVE":
        x = lab[p["node"]]; nodes[x] -= 1
        a, b = lab[p["pred"]], lab[p["succ"]]
        tr[(a, x, p["g_in"])] -= 1; tr[(x, b, p["g_out"])] -= 1; tr[(a, b, p["g_in"])] += 1
    elif k == "REDIRECT":
        a, v, w = lab[p["u"]], lab[p["v"]], lab[p["w"]]
        tr[(a, v, p["guard"])] -= 1; tr[(a, w, p["guard"])] += 1
    return +nodes, +tr


EXP_COST = {"IDENT": (0, 0), "RENAME": (0, 0), "ACT_LABEL": (1, 0), "DEC_LABEL": (1, 0), "INSERT": (4, 4), "REMOVE": (4, 4), "REDIRECT": (2, None)}
EXP_NODES = {"IDENT": 0, "RENAME": 0, "ACT_LABEL": 0, "DEC_LABEL": 0, "INSERT": 1, "REMOVE": -1, "REDIRECT": 0}
EXP_EDGES = {"IDENT": 0, "RENAME": 0, "ACT_LABEL": 0, "DEC_LABEL": 0, "INSERT": 1, "REMOVE": -1, "REDIRECT": 0}
EXP_BRK = {"IDENT": {}, "RENAME": {}, "ACT_LABEL": {"node_relabel": 1}, "DEC_LABEL": {"node_relabel": 1},
           "INSERT": {"node_insertion": 1, "edge_deletion": 1, "edge_insertion": 2},
           "REMOVE": {"node_deletion": 1, "edge_deletion": 2, "edge_insertion": 1},
           "REDIRECT": {"edge_deletion": 1, "edge_insertion": 1}}


def coverage_expect(bid, g, edit):
    """Expected effect on each requirement covered in the baseline."""
    out = {}
    for rid, *_ in R[int(bid[1:4])]["items"]:
        st, labels, _ = COV[(bid, rid)]
        if st != "Covered":
            out[rid] = f"not testable on this baseline (already {st})"; continue
        carriers = [n["id"] for n in g["nodes"] if n["label"] in labels]
        hit = edit.get("node") if edit["kind"] in ("ACT_LABEL", "DEC_LABEL", "REMOVE") else None
        if hit in carriers:
            out[rid] = "Becomes Missing (only carrier changed/removed)" if len(carriers) == 1 else "Still Covered (another carrier node remains)"
        else:
            out[rid] = "Unchanged (Covered)"
    return out


def coverage_observed(bid, g, mg, edit):
    out = {}
    for rid, *_ in R[int(bid[1:4])]["items"]:
        st, labels, _ = COV[(bid, rid)]
        if st != "Covered":
            out[rid] = f"not testable on this baseline (already {st})"; continue
        n0 = sum(n["label"] in labels for n in g["nodes"]); n1 = sum(n["label"] in labels for n in mg["nodes"])
        out[rid] = "Becomes Missing (only carrier changed/removed)" if n1 == 0 else (
            "Still Covered (another carrier node remains)" if n1 < n0 else "Unchanged (Covered)")
    return out


# ------------------------------------------------------------------ eligibility & mutation
def sites(bid, code, g):
    lines = code.split("\n"); acts = action_lines(lines); decs = decision_lines(lines)
    A = [n for n in g["nodes"] if n["type"] == "Action"]; Dn = [n for n in g["nodes"] if n["type"] == "Decision"]
    assert len(A) == len(acts) and len(Dn) == len(decs), (bid, len(A), len(acts), len(Dn), len(decs))
    outs = Counter(e["src"] for e in g["edges"]); ins = Counter(e["dst"] for e in g["edges"])
    succ = {}; pred = {}
    for e in g["edges"]:
        succ.setdefault(e["src"], []).append(e); pred.setdefault(e["dst"], []).append(e)
    pairs = {(e["src"], e["dst"]) for e in g["edges"]}
    S = {"IDENT": [None], "RENAME": [None]}
    S["ACT_LABEL"] = [k for k, (a, b, back) in enumerate(acts) if not back]
    S["DEC_LABEL"] = [k for k, l in enumerate(decs) if raw_cond(lines[l]) is not None]
    st = []      # insertion: action followed (in text) by an action or stop, single unguarded out-edge
    for k, (a, b, back) in enumerate(acts):
        if back or outs[A[k]["id"]] != 1:
            continue
        nxt = next((l.strip().lower() for l in lines[b + 1:] if l.strip()), "")
        if nxt.startswith(":") or nxt in ("stop", "end"):
            if succ[A[k]["id"]][0]["guard"] == "":
                st.append(k)
    S["INSERT"] = st
    rem = []     # removal: covered planned target (baseline 'Removal targets'), simple in/out, no parallel edge created
    for k, (a, b, back) in enumerate(acts):
        nid = A[k]["id"]
        if back or ins[nid] != 1 or outs[nid] != 1:
            continue
        p, s_ = pred[nid][0]["src"], succ[nid][0]["dst"]
        if (p, s_) in pairs or s_ == nid or p == nid:
            continue
        rem.append(k)
    S["REMOVE"] = rem
    red = []     # redirect: u->v with indeg(v)>=2, v has one successor w (not Join), no u->w yet
    for e in g["edges"]:
        u, v = e["src"], e["dst"]
        if ins[v] >= 2 and outs[v] == 1:
            w = succ[v][0]["dst"]
            wt = next(n["type"] for n in g["nodes"] if n["id"] == w)
            if w != u and (u, w) not in pairs and wt not in ("Join", "Fork"):
                red.append((u, v, w, e["guard"]))
    S["REDIRECT"] = red
    return lines, acts, decs, A, Dn, S, pred, succ


def mutate(bid, code, g, kind, rng, removal_nodes):
    lines, acts, decs, A, Dn, S, pred, succ = sites(bid, code, g)
    edit = dict(kind=kind); mcode = None; mg = None
    if kind == "IDENT":
        mcode = code; desc = "Exact copy of the baseline (PlantUML text and graph identical)."
    elif kind == "RENAME":
        ids = [n["id"] for n in g["nodes"]]; new = rng.sample(range(16 ** 4, 16 ** 5), len(ids))
        mp = {a: f"n{b:05x}" for a, b in zip(ids, new)}
        mg = copy.deepcopy(g)
        for n in mg["nodes"]:
            n["id"] = mp[n["id"]]
        for e in mg["edges"]:
            e["src"], e["dst"] = mp[e["src"]], mp[e["dst"]]
        rng.shuffle(mg["nodes"]); rng.shuffle(mg["edges"])
        for k, e in enumerate(mg["edges"], 1):
            e["id"] = f"e{k:03d}"
        desc = (f"All {len(ids)} node IDs replaced by random hexadecimal IDs (e.g. {ids[0]} → {mp[ids[0]]}); node and edge order shuffled; "
                "labels, guards and connections unchanged. PlantUML has no node IDs, so its text is unchanged.")
        mcode = code
    elif kind in ("ACT_LABEL", "DEC_LABEL"):
        if kind == "ACT_LABEL":
            k = rng.choice(S["ACT_LABEL"]); a, b, _ = acts[k]; node = A[k]
            ind = lines[a][:len(lines[a]) - len(lines[a].lstrip())]
            new = lines[:a] + [f"{ind}:{NEW_ACT};"] + lines[b + 1:]
            newlab, where = NEW_ACT, f"line {a + 1}"
        else:
            k = rng.choice(S["DEC_LABEL"]); l = decs[k]; node = Dn[k]
            rc = raw_cond(lines[l]); new = list(lines)
            new[l] = lines[l].replace(f"({rc})", f"({NEW_DEC})", 1); assert new[l] != lines[l]
            newlab, where = NEW_DEC, f"line {l + 1}"
        mcode = "\n".join(new)
        edit.update(node=node["id"], new=newlab, old=node["label"])
        desc = f"{'Action' if kind == 'ACT_LABEL' else 'Decision'} {bid}.{node['id']} '{node['label']}' relabelled to '{newlab}' ({where}); structure untouched."
    elif kind == "INSERT":
        k = rng.choice(S["INSERT"]); a, b, _ = acts[k]; node = A[k]; e = succ[node["id"]][0]
        ind = lines[a][:len(lines[a]) - len(lines[a].lstrip())]
        mcode = "\n".join(lines[:b + 1] + [f"{ind}:{INS_ACT};"] + lines[b + 1:])
        edit.update(pred=node["id"], succ=e["dst"], guard=e["guard"])
        tgt = next(n for n in g["nodes"] if n["id"] == e["dst"])
        desc = (f"Inserted action '{INS_ACT}' after {bid}.{node['id']} '{node['label']}' (line {b + 1}); "
                f"edge {node['id']}→{e['dst']} ('{tgt['label'] or tgt['type']}') becomes {node['id']}→new→{e['dst']}.")
    elif kind == "REMOVE":
        k = removal_nodes; a, b, _ = acts[k]; node = A[k]
        p, s_ = pred[node["id"]][0], succ[node["id"]][0]
        mcode = "\n".join(lines[:a] + lines[b + 1:])
        edit.update(node=node["id"], pred=p["src"], succ=s_["dst"], g_in=p["guard"], g_out=s_["guard"])
        desc = (f"Removed action {bid}.{node['id']} '{node['label']}' (lines {a + 1}-{b + 1}); its predecessor {p['src']} "
                f"now connects directly to its successor {s_['dst']}.")
    elif kind == "REDIRECT":
        u, v, w, gd = rng.choice(S["REDIRECT"])
        mg = copy.deepcopy(g)
        e = next(x for x in mg["edges"] if x["src"] == u and x["dst"] == v and x["guard"] == gd)
        e["dst"] = w
        lab = {n["id"]: (n["label"] or n["type"]) for n in g["nodes"]}
        edit.update(u=u, v=v, w=w, guard=gd)
        desc = (f"Edge {e['id']} {u}→{v} ('{lab[u]}' → '{lab[v]}'{', guard ' + repr(gd) if gd else ''}) redirected to {u}→{w} "
                f"('{lab[w]}'), bypassing {v}. Graph-level change: not expressible as a single edit in block-structured PlantUML.")
    if mg is None:
        mg, _ = graph_of(mcode)
    return mcode, mg, edit, desc


def expected_text(kind, g, edit):
    N, E = len(g["nodes"]), len(g["edges"])
    cL, cU = EXP_COST[kind]
    N2, E2 = N + EXP_NODES[kind], E + EXP_EDGES[kind]
    size = N + N2 + E + E2
    nodes_ms, tr_ms = apply_to_multisets(g, edit)
    nb = Counter(gcompare._lab(n, True) for n in g["nodes"])
    expJn = gcompare.jaccard(nb, nodes_ms); expJe = gcompare.jaccard(gcompare.triples(g), tr_ms)
    exp = dict(ged_labelled=cL, ged_unlabelled=cU, sim_labelled=1 - cL / size, sim_unlabelled=None if cU is None else 1 - cU / size,
               node_label_jaccard=expJn, edge_label_jaccard=expJe, n_nodes=N2, n_edges=E2, breakdown=EXP_BRK[kind])
    exp["id_edge_overlap"] = {"IDENT": "= 1", "RENAME": "= 0 (every ID differs)", "ACT_LABEL": "= 1", "DEC_LABEL": "= 1",
                              "INSERT": "< 1 (IDs after the insertion shift)", "REMOVE": "< 1 (IDs after the removal shift)",
                              "REDIRECT": f"= {(E - 1) / (E + 1):.4f} (one ID-keyed edge differs)"}[kind]
    exp["dmc_skeleton"] = "n/a (no PlantUML edit)" if kind == "REDIRECT" else "= 1 (actions and decision labels are not skeleton tokens)"
    return exp
