import json, random, re
from collections import Counter
import core
from reqs import R
from coverage import COV

SEED = 20261106
TYPES = ["ADD_DM", "REMOVE_DM", "ADD_FJ", "REWIRE", "REWORD"]
NAMES = {"ADD_DM": "Add one complete decision–merge structure",
         "REMOVE_DM": "Remove a complete decision–merge structure and reconnect the remaining flow",
         "ADD_FJ": "Add one complete fork–join structure",
         "REWIRE": "Change connections while preserving all control-node counts",
         "REWORD": "Change only action or condition wording"}

VERBS = {"display": "show", "show": "display", "send": "transmit", "check": "verify", "verify": "check", "update": "modify",
         "select": "choose", "choose": "select", "enter": "input", "input": "enter", "retrieve": "fetch", "fetch": "retrieve",
         "notify": "alert", "generate": "create", "create": "generate", "open": "launch", "review": "examine", "calculate": "compute",
         "submit": "send", "save": "store", "store": "save", "log": "record", "record": "log", "identify": "determine",
         "process": "handle", "validate": "check", "compose": "write", "receive": "get", "add": "insert", "remove": "delete",
         "grant": "allow", "restrict": "limit", "track": "monitor", "monitor": "track", "view": "see", "load": "fetch",
         "displays": "shows", "sends": "transmits", "checks": "verifies", "updates": "modifies", "retrieves": "fetches",
         "generates": "creates", "notifies": "alerts", "validates": "checks", "saves": "stores", "stores": "saves",
         "selects": "chooses", "enters": "inputs", "processes": "handles", "identifies": "determines", "fetches": "retrieves",
         "calculates": "computes", "records": "logs", "logs": "records", "reviews": "examines", "views": "sees"}
CONDW = {"valid": "acceptable", "available": "present", "found": "located", "successful": "completed", "enabled": "switched on",
         "blocked": "suspended", "approved": "accepted", "correct": "right", "exists": "is present", "achieved": "reached",
         "enrolled": "registered", "changed": "modified", "paid": "settled", "made": "completed", "unavailable": "not available"}


def recase(src, new):
    return new[0].upper() + new[1:] if src[0].isupper() else new


def scan(code):
    """Raw-line scanner: action lines, if-blocks (with else / elseif positions, depth, branch content)."""
    lines = code.split("\n")
    acts, ifs, stack, in_note, in_multi = [], [], [], False, False
    for i, raw in enumerate(lines):
        t = raw.strip(); low = t.lower()
        if in_note:
            if low.startswith("end note"):
                in_note = False
            continue
        if in_multi:
            if t.endswith(core.ACTION_END):
                in_multi = False
            continue
        if re.match(r"^note\b", low):
            if ":" not in t:
                in_note = True
            continue
        if t.startswith(":"):
            if t.endswith(core.ACTION_END):
                acts.append(dict(line=i, label=core.action_label(t), depth=len(stack)))
                for b in stack:
                    if b["kind"] == "if":
                        b["k"] += 1
            else:
                in_multi = True
                for b in stack:
                    if b["kind"] == "if":
                        b["k"] += 1; b["multi"] = True
            continue
        if re.match(r"^if\s*\(", low):
            for b in stack:
                b["nested"] = True
            stack.append(dict(kind="if", start=i, else_=None, elseif=False, nested=False, stop=False, k=0, multi=False,
                              depth=len(stack), cond=core.clean_cond(re.match(r"^if\s*\((.*)\)\s*then", t, re.I).group(1)
                                                                    if re.match(r"^if\s*\((.*)\)\s*then", t, re.I) else "")))
        elif low.startswith("elseif"):
            stack[-1]["elseif"] = True
        elif low.startswith("else"):
            stack[-1]["else_"] = i
        elif low.startswith("endif"):
            b = stack.pop(); b["end"] = i; ifs.append(b)
        elif re.match(r"^(while|repeat|fork)\b", low) and not low.startswith(("repeat while", "fork again")):
            for b in stack:
                b["nested"] = True
            stack.append(dict(kind="loop"))
        elif low.startswith(("endwhile", "repeat while", "end fork", "end merge")):
            stack.pop()
        elif low in ("stop", "end", "kill", "detach", "break") or low.startswith("backward"):
            for b in stack:
                if b["kind"] == "if":
                    b["stop"] = True
    return lines, acts, ifs


def node_of(g, kind, label, occ):
    hits = [n for n in g.nodes if n["type"] == kind and n["label"] == label]
    return hits[occ] if occ < len(hits) else None


def occurrence(items, idx, key):
    return sum(1 for x in items[:idx] if x[key] == items[idx][key])


def eligible(d, g):
    lines, acts, ifs = scan(d["code"])
    ok = {"ADD_DM": bool(acts), "ADD_FJ": bool(acts)}
    ok["REMOVE_DM"] = [b for b in ifs if not b["elseif"] and not b["nested"] and not b["stop"] and not b["multi"]]
    ok["REWIRE"] = [b for b in ifs if not b["elseif"]]
    rew = []
    for j, a in enumerate(acts):
        words = a["label"].split()
        for wi, w in enumerate(words[:3]):
            if w.lower() in VERBS:
                rew.append(("Action", j, wi)); break
    decs = [n for n in g.nodes if n["type"] == "Decision"]
    for b in ifs:
        for w in re.findall(r"[A-Za-z]+", b["cond"]):
            if w.lower() in CONDW:
                rew.append(("Decision", b, w)); break
    ok["REWORD"] = rew
    return lines, acts, ifs, ok


def coverage_carriers(base_id):
    out = {}
    for (did, rid), (st, labels, note) in COV.items():
        if did == base_id and st == "Covered":
            out[rid] = labels
    return out


def mutate(d, g, typ, rng):
    lines, acts, ifs, ok = eligible(d, g)
    bid = d["id"]
    carriers = coverage_carriers(bid)
    exp = dict(Decision=0, Merge=0, Fork=0, Join=0, Action=0, nodes=0, edges=0, places=0, transitions=0)
    cov_exp = {rid: "Unchanged (Covered)" for rid in carriers}
    loc, desc, extra = "", "", ""
    new = list(lines)

    if typ in ("ADD_DM", "ADD_FJ"):
        j = rng.randrange(len(acts)); a = acts[j]
        n = node_of(g, "Action", a["label"], occurrence(acts, j, "label"))
        ind = re.match(r"^(\s*)", lines[a["line"]]).group(1)
        if typ == "ADD_DM":
            block = [f"{ind}if (Additional review required?) then (yes)", f"{ind}  :Perform additional review;", f"{ind}else (no)", f"{ind}endif"]
            exp.update(Decision=1, Merge=1, Action=1, nodes=3, edges=4, places=4, transitions=5)
            desc = "Inserted 'if (Additional review required?) then (yes) :Perform additional review; else (no) endif' directly after the action."
            extra = "New decision 'Additional review required?' is generated (not a story condition). Graph stays connected; Petri net stays sound."
        else:
            block = [f"{ind}fork", f"{ind}  :Record audit log entry;", f"{ind}fork again", f"{ind}  :Update usage statistics;", f"{ind}end fork"]
            exp.update(Fork=1, Join=1, Action=2, nodes=4, edges=5, places=5, transitions=4)
            desc = "Inserted 'fork :Record audit log entry; fork again :Update usage statistics; end fork' directly after the action."
            extra = "Two new concurrent actions; reachable markings increase (interleavings). Petri net stays sound and safe."
        new[a["line"] + 1:a["line"] + 1] = block
        loc = f"after {bid}.{n['id']} '{a['label']}'"

    elif typ == "REMOVE_DM":
        b = rng.choice(ok["REMOVE_DM"])
        inner = [x for x in acts if b["start"] < x["line"] < b["end"]]
        dn = [n for n in g.nodes if n["type"] == "Decision" and n["label"] == b["cond"]]
        di = sum(1 for x in ifs if x["start"] < b["start"] and x["cond"] == b["cond"])
        dnode = dn[di]
        rem_nodes = [dnode["id"]]
        for x in inner:
            idx = acts.index(x)
            rem_nodes.append(node_of(g, "Action", x["label"], occurrence(acts, idx, "label"))["id"])
        # merge node = target of the branch exits
        succ = {e["src"]: [] for e in g.edges}
        for e in g.edges:
            succ.setdefault(e["src"], []).append(e["dst"])
        k = len(inner)
        mnode = None
        cand = [n for n in g.nodes if n["type"] == "Merge"]
        for m in cand:
            preds = [e["src"] for e in g.edges if e["dst"] == m["id"]]
            if preds and all(p in rem_nodes for p in preds):
                mnode = m; break
        rem_nodes.append(mnode["id"])
        exp.update(Decision=-1, Merge=-1, Action=-k, nodes=-(k + 2), edges=-(k + 3), places=-(k + 3), transitions=-(k + 4))
        for rid, labels in carriers.items():
            carrier_nodes = {n["id"] for n in g.nodes if n["label"] in labels}   # every node carrying the requirement
            if carrier_nodes and carrier_nodes <= set(rem_nodes):
                cov_exp[rid] = "Becomes Missing (all carrier nodes removed)"
            elif carrier_nodes & set(rem_nodes):
                cov_exp[rid] = "Still Covered (some carrier nodes removed)"
        del new[b["start"]:b["end"] + 1]
        loc = f"removed {', '.join(bid + '.' + x for x in rem_nodes)}"
        desc = (f"Deleted the whole if…endif block on decision '{b['cond']}' ({k} branch action{'s' if k != 1 else ''}); "
                f"the node before the block now connects directly to the node after it.")
        extra = "Reconnected flow; no unreachable nodes or dead ends expected; Petri net stays sound."

    elif typ == "REWIRE":
        b = rng.choice(ok["REWIRE"])
        dn = [n for n in g.nodes if n["type"] == "Decision" and n["label"] == b["cond"]]
        di = sum(1 for x in ifs if x["start"] < b["start"] and x["cond"] == b["cond"])
        dnode = dn[di]
        then_part = lines[b["start"] + 1:(b["else_"] if b["else_"] is not None else b["end"])]
        else_part = lines[b["else_"] + 1:b["end"]] if b["else_"] is not None else []
        else_line = lines[b["else_"]] if b["else_"] is not None else re.match(r"^(\s*)", lines[b["start"]]).group(1) + "else"
        new[b["start"]:b["end"] + 1] = [lines[b["start"]]] + else_part + [else_line] + then_part + [lines[b["end"]]]
        guards = [e for e in g.edges if e["src"] == dnode["id"]]
        loc = f"decision {bid}.{dnode['id']} '{b['cond']}'"
        desc = ("Swapped the contents of the two branches; guard labels stay in place, so each guard now leads to the other branch's flow."
                + ("" if b["else_"] is not None else " (The decision had no else branch; an explicit 'else' was added for the swap.)"))
        carried = [rid for rid, labels in carriers.items() if b["cond"] in labels]
        if carried:
            for rid in carried:
                cov_exp[rid] = "Label still present, but branch logic inverted: the required condition now leads to the wrong behaviour"
        for rid, labels in carriers.items():
            if rid not in carried and any(b["start"] < x["line"] < b["end"] and x["label"] in labels for x in acts):
                cov_exp[rid] = "Label still present, but now reached under the opposite guard"
        extra = ("All node, edge and control-node counts unchanged; graph isomorphic when guard labels are ignored; "
                 "only the guard→target mapping of this decision changes. Petri net size and soundness unchanged.")

    else:  # REWORD
        item = rng.choice(ok["REWORD"])
        if item[0] == "Action":
            _, j, wi = item; a = acts[j]
            n = node_of(g, "Action", a["label"], occurrence(acts, j, "label"))
            words = a["label"].split(); old = words[wi]
            words[wi] = recase(old, VERBS[old.lower()])
            newlab = " ".join(words)
            raw = lines[a["line"]]
            new[a["line"]] = raw.replace(a["label"], newlab, 1)
            assert new[a["line"]] != raw
            loc = f"{bid}.{n['id']} '{a['label']}' → '{newlab}'"
            oldlab = a["label"]
        else:
            _, b, w = item
            dn = [n for n in g.nodes if n["type"] == "Decision" and n["label"] == b["cond"]]
            di = sum(1 for x in ifs if x["start"] < b["start"] and x["cond"] == b["cond"])
            n = dn[di]
            newlab = re.sub(rf"\b{w}\b", recase(w, CONDW[w.lower()]), b["cond"], count=1)
            raw = lines[b["start"]]
            new[b["start"]] = raw.replace(w, recase(w, CONDW[w.lower()]), 1)
            loc = f"{bid}.{n['id']} '{b['cond']}' → '{newlab}'"
            oldlab = b["cond"]
        desc = f"Reworded one {'action' if item[0] == 'Action' else 'condition'} label with a meaning-preserving synonym; nothing else changed."
        for rid, labels in carriers.items():
            if oldlab in labels:
                cov_exp[rid] = "Exact label changes; requirement should stay Covered under the new wording (meaning preserved)"
        extra = "Graph, edges, guards and Petri net identical apart from one node label."
        exp["reworded"] = (oldlab, newlab, n["id"])
    return "\n".join(new), dict(type=typ, change=NAMES[typ], location=loc, description=desc, deltas=exp, coverage=cov_exp, notes=extra)


def plan(baselines):
    rng = random.Random(SEED)
    pool = TYPES * (len(baselines) // len(TYPES) + 1)
    rng.shuffle(pool)
    out = []
    for d, g in baselines:
        _, _, _, ok = eligible(d, g)
        typ = pool.pop()
        if not ok[typ]:
            alts = [t for t in TYPES if ok[t]]
            typ = rng.choice(alts)
        out.append((d, g, typ))
    return out, rng
