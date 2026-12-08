"""
Baseline analysis core for PlantUML activity diagrams (new activity syntax).

parse(code)          -> AST
build_graph(ast)     -> nodes, edges (stable IDs in document order)
reachability(g)      -> unreachable-from-start, no-path-to-final
to_petri(g)          -> workflow net (places, transitions)
analyse_petri(net)   -> state-space based properties (soundness etc.)
node_type_paths(g)   -> unique node-type sequences, edge-simple paths start -> end

Normalisation (documented):
  * if/elseif/else/endif : one Decision per if/elseif; a Merge is created at endif
    only when >= 2 branches continue (this is what PlantUML draws).
  * while/endwhile       : loop-entry Merge + Decision (PlantUML draws one diamond
    that both receives the loop-back edge and branches; we split it so every node
    has a single role).
  * repeat/repeat while  : Merge at loop start, Decision at loop end; `backward:`
    actions sit on the loop-back edge.
  * fork/fork again/end fork : Fork + Join (Join receives only branches that
    continue); `end merge` gives a Merge.
  * stop / end           : Final (explicit final node). kill/detach end a flow
    without a final node.
  * A flow that reaches @enduml without stop/end is left dangling (no final).
"""
import re
from collections import deque, defaultdict

ACTION_END = (";", "|", "<", ">", "/", "]", "}")


# ----------------------------------------------------------------- lexing
def clean_lines(code):
    out, in_note = [], False
    for raw in code.splitlines():
        t = raw.strip()
        if not t:
            continue
        low = t.lower()
        if in_note:
            if low.startswith("end note") or low == "endnote":
                in_note = False
            continue
        if t.startswith("```") or low.startswith("@startuml") or low.startswith("@enduml"):
            continue
        if t.startswith("'") or low.startswith(("skinparam", "title", "!", "scale", "caption", "legend", "header", "footer")):
            continue
        if re.match(r"^\|[^|]*\|", t):              # swimlane
            continue
        if re.match(r"^(floating\s+)?note\b", low):
            if ":" not in t:                       # multi-line note
                in_note = True
            continue
        out.append(t)
    # join multi-line actions
    joined, buf = [], None
    for t in out:
        if buf is not None:
            buf += " " + t
            if t.rstrip().endswith(ACTION_END):
                joined.append(buf); buf = None
            continue
        if (t.startswith(":") or t.lower().startswith("backward:") or t.lower().startswith("backward :")) \
                and not t.rstrip().endswith(ACTION_END):
            buf = t
            continue
        joined.append(t)
    if buf is not None:
        joined.append(buf)
    return joined


def action_label(t):
    t = t[t.index(":") + 1:]
    t = t.rstrip()
    if t.endswith(ACTION_END):
        t = t[:-1]
    t = t.replace("\\n", " ")
    return re.sub(r"\s+", " ", t).strip()


def clean_cond(s):
    return re.sub(r"\s+", " ", (s or "").replace("\\n", " ")).strip()


def paren(s):
    m = re.match(r"^\s*\((.*)\)\s*$", s or "")
    return m.group(1).strip() if m else None


# ----------------------------------------------------------------- parsing
class ParseError(Exception):
    pass


def parse(code):
    lines = clean_lines(code)
    pos = 0
    warnings = []

    def block(stop_pred):
        nonlocal pos
        items = []
        while pos < len(lines):
            t = lines[pos]
            low = t.lower()
            if stop_pred(low):
                return items
            pos += 1
            if low == "start":
                items.append(("start",))
            elif low in ("stop", "end"):
                items.append(("final", low))
            elif low in ("kill", "detach"):
                items.append(("kill", low))
            elif low == "break":
                items.append(("break",))
            elif t.startswith(":"):
                items.append(("action", action_label(t)))
            elif low.startswith("backward"):
                items.append(("backward", action_label(t)))
            elif t.startswith("->") or t.startswith("-[") or t.startswith("-->"):
                lab = re.sub(r"^-+(\[[^\]]*\])?>", "", t).rstrip(";").strip()
                items.append(("arrow", lab))
            elif re.match(r"^if\s*\(", low):
                m = re.match(r"^if\s*\((.*)\)\s*then\s*(\(.*\))?\s*$", t, re.I)
                if not m:
                    m2 = re.match(r"^if\s*\((.*)\)\s*$", t, re.I)
                    if not m2:
                        raise ParseError(f"bad if: {t}")
                    cond, lab = m2.group(1), None
                else:
                    cond, lab = m.group(1), paren(m.group(2))
                branches = []
                body = block(lambda l: l.startswith("elseif") or l.startswith("else") or l.startswith("endif"))
                branches.append((cond.strip(), lab, body))
                else_lab, else_body = None, None
                while True:
                    if pos >= len(lines):
                        raise ParseError("unterminated if")
                    t2 = lines[pos]; l2 = t2.lower()
                    if l2.startswith("endif"):
                        pos += 1; break
                    if l2.startswith("elseif"):
                        m = re.match(r"^elseif\s*\((.*?)\)\s*(?:then\s*(\(.*\))?)?\s*$", t2, re.I)
                        if not m:
                            raise ParseError(f"bad elseif: {t2}")
                        pos += 1
                        b = block(lambda l: l.startswith("elseif") or l.startswith("else") or l.startswith("endif"))
                        branches.append((m.group(1).strip(), paren(m.group(2)), b))
                        continue
                    if l2.startswith("else"):
                        else_lab = paren(t2[4:])
                        pos += 1
                        else_body = block(lambda l: l.startswith("endif") or l.startswith("elseif"))
                        continue
                items.append(("if", branches, else_lab, else_body))
            elif re.match(r"^switch\s*\(", low):
                m = re.match(r"^switch\s*\((.*)\)\s*$", t, re.I)
                if not m:
                    raise ParseError(f"bad switch: {t}")
                cases = []
                while pos < len(lines) and not lines[pos].lower().startswith("case"):
                    if re.match(r"^(endswitch|end switch)", lines[pos].lower()):
                        break
                    warnings.append(f"ignored before first case: {lines[pos]}"); pos += 1
                while pos < len(lines) and lines[pos].lower().startswith("case"):
                    lab = paren(lines[pos][4:]); pos += 1
                    body = block(lambda l: l.startswith("case") or l.startswith("endswitch") or l.startswith("end switch"))
                    cases.append((lab, body))
                if pos >= len(lines):
                    raise ParseError("unterminated switch")
                pos += 1
                items.append(("switch", m.group(1).strip(), cases))
            elif re.match(r"^while\s*\(", low):
                m = re.match(r"^while\s*\((.*?)\)\s*(?:is\s*(\(.*\)))?\s*$", t, re.I)
                cond, lab = m.group(1).strip(), paren(m.group(2))
                body = block(lambda l: l.startswith("endwhile"))
                if pos >= len(lines):
                    raise ParseError("unterminated while")
                end_lab = paren(lines[pos][8:]); pos += 1
                items.append(("while", cond, lab, body, end_lab))
            elif low == "repeat" or (low.startswith("repeat") and not low.startswith("repeat while")):
                rest = t[6:].strip()
                body = []
                if rest.startswith(":"):
                    body.append(("action", action_label(rest)))
                body += block(lambda l: l.startswith("repeat while"))
                if pos >= len(lines):
                    raise ParseError("repeat without 'repeat while'")
                t2 = lines[pos]; pos += 1
                m = re.match(r"^repeat while\s*\((.*?)\)\s*(?:is\s*(\(.*?\)))?\s*(?:not\s*(\(.*?\)))?\s*$", t2, re.I)
                if not m:
                    raise ParseError(f"bad repeat while: {t2}")
                back = [x for x in body if x[0] == "backward"]
                body = [x for x in body if x[0] != "backward"]
                items.append(("repeat", body, m.group(1).strip(), paren(m.group(2)), paren(m.group(3)), back))
            elif low.startswith("repeat while"):
                raise ParseError("'repeat while' without matching 'repeat'")
            elif low == "fork" or low == "split":
                branches = [block(lambda l: l.startswith("fork again") or l.startswith("split again")
                                  or l.startswith("end fork") or l.startswith("end split") or l.startswith("end merge"))]
                kind = None
                while pos < len(lines):
                    l2 = lines[pos].lower()
                    if l2.startswith("fork again") or l2.startswith("split again"):
                        pos += 1
                        branches.append(block(lambda l: l.startswith("fork again") or l.startswith("split again")
                                              or l.startswith("end fork") or l.startswith("end split") or l.startswith("end merge")))
                        continue
                    kind = "merge" if l2.startswith("end merge") else "join"
                    pos += 1
                    break
                if kind is None:
                    warnings.append("fork not closed (no 'end fork') before end of diagram")
                items.append(("fork", branches, kind))
            elif low.startswith(("endif", "endwhile", "else", "elseif", "fork again", "end fork", "end merge", "case", "endswitch", "end switch")):
                raise ParseError(f"unexpected '{t}'")
            else:
                warnings.append(f"ignored line: {t}")
        return items

    ast = block(lambda l: False)
    return ast, warnings


# ----------------------------------------------------------------- graph
class Graph:
    def __init__(self):
        self.nodes = []      # dict(id, type, label)
        self.edges = []      # dict(id, src, dst, guard)

    def add(self, typ, label=""):
        nid = f"N{len(self.nodes) + 1:02d}"
        self.nodes.append(dict(id=nid, type=typ, label=label))
        return nid

    def link(self, src, dst, guard=None):
        eid = f"E{len(self.edges) + 1:02d}"
        self.edges.append(dict(id=eid, src=src, dst=dst, guard=guard or ""))

    def node(self, nid):
        return next(n for n in self.nodes if n["id"] == nid)


def build_graph(ast):
    g = Graph()
    dangling_warn = []

    BRK = "\x00break"

    def connect(cur, nid):
        for src, lab in cur:
            g.link(src, nid, None if lab == BRK else lab)

    def run(items, cur, loop_breaks):
        pending = None
        for it in items:
            k = it[0]
            if pending is not None:
                cur = [(s, pending if not l else l) for s, l in cur]
                pending = None
            if k == "start":
                n = g.add("Start", "start"); connect(cur, n); cur = [(n, None)]
            elif k == "action":
                n = g.add("Action", it[1]); connect(cur, n); cur = [(n, None)]
            elif k == "final":
                n = g.add("Final", it[1]); connect(cur, n); cur = []
            elif k == "kill":
                cur = []
            elif k == "arrow":
                pending = it[1]
            elif k == "break":
                if loop_breaks is None:
                    dangling_warn.append("break outside loop ignored")
                else:
                    loop_breaks.extend((s_, BRK) for s_, _ in cur)
                cur = []
            elif k == "backward":
                raise ParseError("'backward:' used outside a repeat loop")
            elif k == "if":
                branches, else_lab, else_body = it[1], it[2], it[3]
                exits = []
                prev = cur
                for i, (cond, lab, body) in enumerate(branches):
                    d = g.add("Decision", clean_cond(cond))
                    connect(prev, d)
                    exits += run(body, [(d, lab)], loop_breaks)
                    prev = [(d, None)]          # next elseif / else hangs off this decision
                    last_d = d
                if else_body is not None:
                    exits += run(else_body, [(last_d, else_lab)], loop_breaks)
                else:
                    exits.append((last_d, else_lab))
                if len(exits) >= 2:
                    m = g.add("Merge", "")
                    connect(exits, m); cur = [(m, None)]
                else:
                    cur = exits
            elif k == "switch":
                d = g.add("Decision", clean_cond(it[1])); connect(cur, d)
                exits = []
                for lab, body in it[2]:
                    exits += run(body, [(d, lab)], loop_breaks)
                if len(exits) >= 2:
                    m = g.add("Merge", ""); connect(exits, m); cur = [(m, None)]
                else:
                    cur = exits
            elif k == "while":
                cond, lab, body, end_lab = it[1], it[2], it[3], it[4]
                m = g.add("Merge", "loop entry"); connect(cur, m)
                d = g.add("Decision", clean_cond(cond)); g.link(m, d)
                brks = []
                back = run(body, [(d, lab)], brks)
                connect(back, m)
                cur = [(d, end_lab)] + brks
            elif k == "repeat":
                body, cond, is_lab, not_lab, back = it[1], it[2], it[3], it[4], it[5]
                m = g.add("Merge", "repeat start"); connect(cur, m)
                brks = []
                ex = run(body, [(m, None)], brks)
                d = g.add("Decision", clean_cond(cond)); connect(ex, d)
                if back:
                    prev = [(d, is_lab)]
                    for b in back:
                        bn = g.add("Action", b[1]); connect(prev, bn); prev = [(bn, None)]
                    connect(prev, m)
                else:
                    g.link(d, m, is_lab)
                cur = [(d, not_lab)] + brks
            elif k == "fork":
                branches, kind = it[1], it[2]
                f = g.add("Fork", ""); connect(cur, f)
                exits = []
                for b in branches:
                    exits += run(b, [(f, None)], loop_breaks)
                if kind is None:
                    cur = exits                 # unclosed: flows stay open
                elif not exits:
                    cur = []
                else:
                    j = g.add("Join" if kind == "join" else "Merge", "")
                    connect(exits, j); cur = [(j, None)]
        if pending is not None:
            cur = [(s, pending if not l else l) for s, l in cur]
        return cur

    leftover = [(s_, None if l_ == BRK else l_) for s_, l_ in run(ast, [], None)]
    return g, leftover, dangling_warn


# ----------------------------------------------------------------- reachability
def reachability(g):
    succ, pred = defaultdict(list), defaultdict(list)
    for e in g.edges:
        succ[e["src"]].append(e["dst"]); pred[e["dst"]].append(e["src"])
    starts = [n["id"] for n in g.nodes if n["type"] == "Start"]
    finals = [n["id"] for n in g.nodes if n["type"] == "Final"]
    fwd = set(starts); q = deque(starts)
    while q:
        x = q.popleft()
        for y in succ[x]:
            if y not in fwd:
                fwd.add(y); q.append(y)
    bwd = set(finals); q = deque(finals)
    while q:
        x = q.popleft()
        for y in pred[x]:
            if y not in bwd:
                bwd.add(y); q.append(y)
    ids = [n["id"] for n in g.nodes]
    unreach = [i for i in ids if i not in fwd]
    nofinal = [i for i in ids if i not in bwd]
    sinks = [n["id"] for n in g.nodes if not succ[n["id"]] and n["type"] != "Final"]
    return unreach, nofinal, sinks


# ----------------------------------------------------------------- Petri net
def to_petri(g, leftover=()):
    """Edge -> place; node -> transition(s). XOR nodes get one transition per branch.
    `leftover` = flows still open at @enduml (no final node); each becomes a dead-end place."""
    left_nodes = defaultdict(int)
    for nid, _ in leftover:
        left_nodes[nid] += 1
    ins, outs = defaultdict(list), defaultdict(list)
    for e in g.edges:
        outs[e["src"]].append(e); ins[e["dst"]].append(e)
    places = ["i", "o"] + [f"p_{e['id']}" for e in g.edges]
    trans = []  # dict(id, node, pre[list], post[list])

    def P(e):
        return f"p_{e['id']}"

    for n in g.nodes:
        nid, typ = n["id"], n["type"]
        I, O = ins[nid], outs[nid]
        O_places = [P(e) for e in O]
        if typ != "Final" and (not O or (left_nodes[nid] and typ in ("Decision", "Fork"))):
            dead = f"stuck_{nid}"; places.append(dead); O_places.append(dead)
        if typ == "Start":
            trans.append(dict(id=f"t_{nid}", node=nid, pre=["i"], post=O_places))
        elif typ == "Final":
            for e in I:
                trans.append(dict(id=f"t_{nid}_{e['id']}", node=nid, pre=[P(e)], post=["o"]))
        elif typ in ("Decision",):
            # single input expected; if several, they act as XOR-merge into the decision
            srcs = [P(e) for e in I] or ["i_none"]
            for s in srcs:
                for op in O_places:
                    tid = f"t_{nid}_{op.replace('p_', '')}" + (f"_{s}" if len(srcs) > 1 else "")
                    trans.append(dict(id=tid, node=nid, pre=[s], post=[op]))
        elif typ == "Merge":
            for e in I:
                trans.append(dict(id=f"t_{nid}_{e['id']}", node=nid, pre=[P(e)], post=O_places[:1] if O_places else []))
        elif typ == "Fork":
            trans.append(dict(id=f"t_{nid}", node=nid, pre=[P(e) for e in I], post=O_places))
        elif typ == "Join":
            trans.append(dict(id=f"t_{nid}", node=nid, pre=[P(e) for e in I], post=O_places))
        else:  # Action (single in / single out by construction)
            if len(I) <= 1:
                trans.append(dict(id=f"t_{nid}", node=nid, pre=[P(e) for e in I], post=O_places))
            else:   # defensive: several inputs treated as XOR-merge
                for e in I:
                    trans.append(dict(id=f"t_{nid}_{e['id']}", node=nid, pre=[P(e)], post=O_places))
    return dict(places=places, transitions=trans)


def analyse_petri(net, max_states=200000, bound_cap=8):
    places = net["places"]; idx = {p: i for i, p in enumerate(places)}
    T = net["transitions"]
    pre = [[idx[p] for p in t["pre"] if p in idx] for t in T]
    post = [[idx[p] for p in t["post"]] for t in T]
    m0 = [0] * len(places); m0[idx["i"]] = 1
    m0 = tuple(m0)
    seen = {m0: 0}; order = [m0]; arcs = defaultdict(list); fired = set()
    q = deque([m0]); unbounded = False; truncated = False
    while q:
        m = q.popleft()
        for ti in range(len(T)):
            if not pre[ti] or any(m[p] < 1 for p in pre[ti]):
                continue
            nm = list(m)
            for p in pre[ti]:
                nm[p] -= 1
            for p in post[ti]:
                nm[p] += 1
            nm = tuple(nm)
            fired.add(ti)
            if max(nm) > bound_cap:
                unbounded = True; continue
            if nm not in seen:
                if len(seen) >= max_states:
                    truncated = True; continue
                seen[nm] = len(order); order.append(nm); q.append(nm)
            arcs[seen[m]].append((ti, seen[nm]))
    o = idx["o"]
    final_marking = tuple(1 if i == o else 0 for i in range(len(places)))
    # option to complete: backward search from markings with o >= 1
    rev = defaultdict(list)
    for s, lst in arcs.items():
        for ti, d in lst:
            rev[d].append(s)
    good = {i for i, m in enumerate(order) if m[o] >= 1}
    q = deque(good); can = set(good)
    while q:
        x = q.popleft()
        for y in rev[x]:
            if y not in can:
                can.add(y); q.append(y)
    option = len(can) == len(order)
    improper = [m for m in order if m[o] >= 1 and m != final_marking]
    deadlocks = [m for i, m in enumerate(order) if not arcs.get(i) and m != final_marking]
    dead_t = [T[i]["id"] for i in range(len(T)) if i not in fired]
    maxtok = max(max(m) for m in order)

    def show(m):
        return "{" + ", ".join(f"{places[i]}" + (f"×{c}" if c > 1 else "") for i, c in enumerate(m) if c) + "}"

    # transitions lying on some run that can still complete (for goal-outcome checks)
    on_completing = set()
    for s, lst in arcs.items():
        for ti, d in lst:
            if d in can:
                on_completing.add(T[ti]["node"])
    final_nodes_fired = sorted({T[i]["node"] for i in fired if "o" in T[i]["post"]})
    return dict(
        places=len(places), transitions=len(T), states=len(order), truncated=truncated,
        unbounded=unbounded, max_tokens=maxtok, safe=(maxtok <= 1 and not unbounded),
        option_to_complete=option, proper_completion=(not improper),
        dead_transitions=dead_t, deadlocks=[show(m) for m in deadlocks[:5]], n_deadlocks=len(deadlocks),
        improper_examples=[show(m) for m in improper[:3]],
        sound=(option and not improper and not dead_t and not unbounded and not truncated),
        nodes_on_completing_runs=on_completing, final_nodes_fired=final_nodes_fired,
    )


# ----------------------------------------------------------------- paths
def node_type_paths(g, limit=20000):
    succ = defaultdict(list)
    for e in g.edges:
        succ[e["src"]].append(e)
    typ = {n["id"]: n["type"] for n in g.nodes}
    start = [n["id"] for n in g.nodes if n["type"] == "Start"]
    paths = set(); count = 0
    if not start:
        return paths, count, False

    stack = [(start[0], (typ[start[0]],), frozenset())]
    capped = False
    while stack:
        x, seq, used = stack.pop()
        outs = [e for e in succ[x] if e["id"] not in used]
        if typ[x] == "Final" or not succ[x]:
            end = seq if typ[x] == "Final" else seq + ("(dangling end)",)
            paths.add(end); count += 1
            if count >= limit:
                capped = True; break
            continue
        if not outs:          # all outgoing edges already used: loop exhausted, path cannot reach an end
            continue
        for e in outs:
            stack.append((e["dst"], seq + (typ[e["dst"]],), used | {e["id"]}))
    return paths, count, capped


def compress(seq):
    out = []
    for s in seq:
        if out and out[-1][0] == s:
            out[-1][1] += 1
        else:
            out.append([s, 1])
    return " → ".join(f"{s}×{c}" if c > 1 else s for s, c in out)
