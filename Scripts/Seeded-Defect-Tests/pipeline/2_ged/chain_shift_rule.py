"""Chain-shift rule for round 2 (GED): predicted vs observed GED for every insertion and removal.

GED-2.0 lets a node change type at cost 1. When the inserted/removed action lies in the
unbranched run of actions directly after a start node or directly before a stop/terminate
node, the whole run can shift by one position, which costs 3 instead of the known edit's 4
(structural variant). In the label-aware 'full' variant the shift is cheaper only when the
edited action is directly next to the start or stop node (no relabelling along the run).

Reads the round-2 mutants workbook and evaluate.py's ged_results.json; writes rule_rows.json
(one row per pair: mutant, change, in start-side run, in stop-side run, directly after start,
directly before stop, predicted struct GED, observed struct GED, predicted full GED,
observed full GED), used by report.py.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json
import openpyxl

G = config.load_metric("ged_analysis")

wb = openpyxl.load_workbook(config.out("2_ged", "Mutants_Round2_20Stories.xlsx"))
CODES = {r[0]: r for r in wb["PlantUML code"].iter_rows(min_row=2, values_only=True)}
RES = json.load(open(config.out("2_ged", "ged_results.json")))


def run_flags(x, k):
    """Position of node k in the script's graph x relative to the start/stop action runs."""
    succ = {i: [] for i in range(x.n)}; pred = {i: [] for i in range(x.n)}
    for u, v, _ in x.edges:
        succ[u].append(v); pred[v].append(u)
    simple = lambda i: x.types[i] == "action" and len(pred[i]) == 1 and len(succ[i]) == 1
    starts = [i for i in range(x.n) if x.types[i] == "start"]
    ends = [i for i in range(x.n) if x.types[i] in ("stop", "terminate")]
    pre = suf = False
    for s in starts:                                   # walk the unbranched action run after each start
        cur = succ[s][0] if len(succ[s]) == 1 else None
        while cur is not None and simple(cur):
            pre |= cur == k
            cur = succ[cur][0]
    for e in ends:                                     # ... and before each stop/terminate
        cur = pred[e][0] if len(pred[e]) == 1 else None
        while cur is not None and simple(cur):
            suf |= cur == k
            cur = pred[cur][0]
    after_start = any(p in starts for p in pred[k])
    before_stop = any(s in ends for s in succ[k])
    return pre, suf, after_start, before_stop


rows = []
for r in RES["rows"]:
    if r["kind"] not in ("INSERT", "REMOVE") or not r["route"].startswith("A"):
        continue
    bcode, mcode = CODES[r["mutant"]][3], CODES[r["mutant"]][4]
    g, *_ = G.parse_diagram(bcode); h, *_ = G.parse_diagram(mcode)
    sig = lambda x, i: (x.types[i], x.labels[i])
    k = next((i for i in range(min(g.n, h.n)) if sig(g, i) != sig(h, i)), min(g.n, h.n))   # the edited node
    pre, suf, a, b = run_flags(h if r["kind"] == "INSERT" else g, k)
    obs_s, obs_f = round(r["struct"]["ged"]), round(r["full"]["ged"])
    rows.append([r["mutant"], r["kind"], pre, suf, a, b, 3 if (pre or suf) else 4, obs_s, 3 if (a or b) else 4, obs_f])

json.dump(rows, open(config.out("2_ged", "rule_rows.json"), "w"))
ok = sum(x[6] == x[7] and x[8] == x[9] for x in rows)
print(f"chain-shift rule: {ok}/{len(rows)} insertions/removals predicted exactly")
