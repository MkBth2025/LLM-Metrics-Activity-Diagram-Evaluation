"""Minimal FR/BR module providing the interface wfn_analysis.py expects (not supplied with the upload).
Reconstructed from the WFN docstring: 'WF structure' = every node lies on a path from the entry to an end;
ends are activity finals (stop) and flow finals (terminate, nodes without successors, flow ends open at the end of the text)."""
import importlib.util, sys
from collections import deque, defaultdict
G = None

def load_ged_module(path):
    global G
    spec = importlib.util.spec_from_file_location("ged_analysis_shared", path)
    G = importlib.util.module_from_spec(spec); sys.modules["ged_analysis_shared"] = G; spec.loader.exec_module(G)
    return G

def reachability(g, open_flows=()):
    out, inc = defaultdict(list), defaultdict(list)
    for u, v, _ in g.edges:
        out[u].append(v); inc[v].append(u)
    starts = [i for i, t in enumerate(g.types) if t == "start"] or ([0] if g.n else [])
    open_nodes = {u for u, _ in open_flows}
    ends = [i for i, t in enumerate(g.types) if t in ("stop", "terminate") or not out[i] or i in open_nodes]
    def bfs(seeds, adj):
        seen = set(seeds); q = deque(seeds)
        while q:
            x = q.popleft()
            for y in adj[x]:
                if y not in seen:
                    seen.add(y); q.append(y)
        return seen
    f, b = bfs(starts, out), bfs(ends, inc)
    return dict(fr=len(f) / g.n if g.n else 1.0, br=len(b) / g.n if g.n else 1.0,
                fr_defect=len(f) < g.n, br_defect=len(b) < g.n, unreachable=sorted(set(range(g.n)) - f), no_end=sorted(set(range(g.n)) - b))

def repairs_in(warn):
    return " | ".join(w for w in (warn or "").split(" | ") if w.startswith(("IMPLICIT_CLOSE", "ORPHAN", "ELSEIF_AFTER_ELSE")))
