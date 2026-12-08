"""Round 3: changes that act on the set of node-type paths, with expected path sets."""
import copy, re
from collections import defaultdict
import core, mut2

SEED = 31415
TYPES = ["INS_TRUNK", "ADD_NEW", "REMOVE_UNIQUE", "LABELS", "ADD_DUP"]
NAMES = {"INS_TRUNK": "Insert one action into a simple start-to-final sequence",
         "ADD_NEW": "Add a branch that introduces a genuinely new node-type sequence",
         "REMOVE_UNIQUE": "Remove a branch that contributes a unique node-type sequence",
         "LABELS": "Change only action and condition labels",
         "ADD_DUP": "Add an alternative branch whose node-type sequence duplicates an existing one"}
INS = "Record intermediate checkpoint"
NEW_BODIES = [  # candidate bodies for a genuinely new branch (tried in order until novel)
    [":Review exception;", "if (Escalation needed?) then (yes)", "  :Escalate case;", "endif"],
    [":Review exception;", ":Prepare escalation;", "if (Escalation needed?) then (yes)", "  :Escalate case;", "endif"],
    [":Review exception;", ":Prepare escalation;", ":Notify reviewer;", "if (Escalation needed?) then (yes)", "  :Escalate case;", "endif", ":Close review;"],
]


# ------------------------------------------------------------------ paths
def id_paths(g):
    """All edge-simple paths from Start to a Final node or an open end, as node-ID tuples."""
    succ = defaultdict(list)
    for e in g["edges"]:
        succ[e["src"]].append(e)
    start = next(n["id"] for n in g["nodes"] if n["type"] == "Start")
    typ = {n["id"]: n["type"] for n in g["nodes"]}
    out, stack = [], [(start, (start,), frozenset())]
    while stack:
        x, seq, used = stack.pop()
        if typ[x] == "Final" or not succ[x]:
            out.append(seq if typ[x] == "Final" else seq + ("<open end>",)); continue
        for e in succ[x]:
            if e["id"] not in used:
                stack.append((e["dst"], seq + (e["dst"],), used | {e["id"]}))
    return out


def type_paths(g):
    typ = {n["id"]: n["type"] for n in g["nodes"]}
    return {tuple(typ.get(x, x) for x in p) for p in id_paths(g)}


def collapse(p):
    out = []
    for t in p:
        if not out or out[-1] != t:
            out.append(t)
    return tuple(out)


def tjs(a, b):
    u = a | b
    return 1.0 if not u else len(a & b) / len(u)


def fmt(p):
    return core.compress(p)


# ------------------------------------------------------------------ text structure
def if_blocks(lines):
    """if-blocks with line positions: if, else, endif; flags for elseif, nested control, terminators."""
    blocks, stack = [], []
    for i, l in enumerate(lines):
        low = l.strip().lower()
        if re.match(r"^if\s*\(", low):
            for b in stack:
                b["nested"] = True
            stack.append(dict(start=i, else_=None, elseif=False, nested=False, term=False))
        elif re.match(r"^(while|repeat|fork|switch)\b", low) and not low.startswith(("repeat while", "fork again")):
            for b in stack:
                b["nested"] = True
            stack.append(dict(start=i, kind="other"))
        elif low.startswith(("endwhile", "repeat while", "end fork", "end merge", "endswitch", "end switch")):
            stack.pop()
        elif low.startswith("elseif") and stack:
            stack[-1]["elseif"] = True
        elif low.startswith("else") and stack:
            stack[-1]["else_"] = i
        elif low.startswith("endif"):
            b = stack.pop(); b["end"] = i; blocks.append(b)
        elif low in ("stop", "end", "kill", "detach", "break") or low.startswith("backward"):
            for b in stack:
                b["term"] = True
    return [b for b in blocks if "kind" not in b]


def simple_body(lines, a, b):
    """True if lines a..b-1 are only single-line actions (or blank)."""
    ls = [l.strip() for l in lines[a:b] if l.strip()]
    return all(l.startswith(":") and l.endswith(";") for l in ls), len(ls)


def decision_index(lines, line_no):
    return mut2.decision_lines(lines).index(line_no)


def ipdom(g, d):
    """Closest node that lies on every path from d to a Final node."""
    succ = defaultdict(list)
    for e in g["edges"]:
        succ[e["src"]].append(e["dst"])
    finals = {n["id"] for n in g["nodes"] if n["type"] == "Final"}
    order, seen, q = [], {d}, [d]
    while q:
        x = q.pop(0)
        for y in succ[x]:
            if y not in seen:
                seen.add(y); order.append(y); q.append(y)

    def reaches_final_without(c):
        st, vis = [d], {d}
        while st:
            x = st.pop()
            if x in finals:
                return True
            for y in succ[x]:
                if y != c and y not in vis:
                    vis.add(y); st.append(y)
        return False
    return next((c for c in order if not reaches_final_without(c)), None)


# ------------------------------------------------------------------ graph edits (the KNOWN edits)
def g_insert_after(g, a, label=INS):
    g = copy.deepcopy(g); e = next(x for x in g["edges"] if x["src"] == a)
    g["nodes"].append(dict(id="X1", type="Action", label=label))
    g["edges"].append(dict(id="EX1", src="X1", dst=e["dst"], guard="")); e["dst"] = "X1"
    return g


def g_add_case(g, d, m, body_types):
    """Add a branch d -> body -> m. body_types: list describing a chain, where ('if', [...]) is a nested if without else."""
    g = copy.deepcopy(g); k = [0]

    def new(t, lab=""):
        k[0] += 1; nid = f"X{k[0]}"; g["nodes"].append(dict(id=nid, type=t, label=lab)); return nid

    def link(u, v):
        k[0] += 1; g["edges"].append(dict(id=f"EX{k[0]}", src=u, dst=v, guard=""))
    cur = [d]
    for item in body_types:
        if item[0] == "Action":
            n = new("Action", item[1])
            for u in cur:
                link(u, n)
            cur = [n]
        else:                                   # nested if (no else) with one action
            dd = new("Decision", item[1]);
            for u in cur:
                link(u, dd)
            a = new("Action", item[2]); link(dd, a)
            mm = new("Merge"); link(a, mm); link(dd, mm); cur = [mm]
    for u in cur:
        link(u, m)
    return g


def g_remove_chain(g, d, chain, m):
    g = copy.deepcopy(g); s = set(chain)
    g["nodes"] = [n for n in g["nodes"] if n["id"] not in s]
    g["edges"] = [e for e in g["edges"] if e["src"] not in s and e["dst"] not in s]
    g["edges"].append(dict(id="EX1", src=d, dst=m, guard=""))
    return g


def g_relabel(g, changes):
    g = copy.deepcopy(g)
    for n in g["nodes"]:
        if n["id"] in changes:
            n["label"] = changes[n["id"]]
    return g


def body_types(body_lines):
    out, i = [], 0
    while i < len(body_lines):
        l = body_lines[i].strip()
        if l.startswith(":"):
            out.append(("Action", l[1:-1])); i += 1
        elif l.lower().startswith("if"):
            cond = re.match(r"^if\s*\((.*)\)", l).group(1); act = body_lines[i + 1].strip()[1:-1]
            out.append(("if", cond, act)); i += 3
        else:
            i += 1
    return out
