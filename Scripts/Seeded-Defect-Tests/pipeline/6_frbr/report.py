"""Round 6 (FR/BR): write results/6_frbr/FRBR2_Baseline_vs_Mutants_Round6.xlsx.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json
import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter
R = json.load(open(config.out("6_frbr", "frbr2_results.json")))
wb = openpyxl.Workbook(); HDR = PatternFill("solid", fgColor="D9E1F2")
def sheet(title, header, rows, widths, flag=(), first=False):
    ws = wb.active if first else wb.create_sheet(title); ws.title = title
    ws.append(header)
    for r in rows: ws.append(r)
    for row in ws.iter_rows():
        for c in row:
            c.font = Font(name="Arial", size=10, bold=(c.row == 1)); c.alignment = Alignment(wrap_text=True, vertical="top")
    for c in ws[1]: c.fill = HDR
    for i, w in enumerate(widths, 1): ws.column_dimensions[get_column_letter(i)].width = w
    for ci in flag:
        for row in ws.iter_rows(min_row=2, min_col=ci, max_col=ci):
            v = str(row[0].value)
            if v in ("Yes", "NO"):
                row[0].fill = PatternFill("solid", fgColor="C6EFCE" if v == "Yes" else "F8CBAD")
    ws.freeze_panes = "B2"; ws.auto_filter.ref = ws.dimensions
yn = lambda b: "Yes" if b else "No"
v4 = lambda v: f"unreachable {v[0]}, traps {v[1]}, implicit ends {v[2]}, not reaching a stop {v[3]}"
readme = [
 ["What was run", "The uploaded frbr_analysis.py (FRBR-2.0), unmodified: load_ged_module() with the uploaded GED-2.0 script, the self-test (passed), and analyse_diagram() (which keeps flows left open at the end of the text). The statistics need two runs per story at three temperatures and were not executed."],
 ["Script's measures", "FR defect: a node not reachable from the entry. BR defect (trap): a node from which no end is reachable, where ends are stop/end, kill/detach and implicit ends (nodes without successors, open flows). Implicit end: a flow that stops without stop/end/kill/detach. BR_strict: only stop/end count as ends. Node-proportion scores fr_prop, br_prop, br_strict_prop are reported for comparability."],
 ["Expected responses", "Stated per change under the script's semantics before running (counts of unreachable nodes, traps, implicit ends and nodes not reaching a stop). Unreachable action: 2 unreachable nodes. Closed loop ending in kill: no trap (kill is an end) but 4 nodes (loop entry, action, loop decision, terminate) do not reach a stop → a BR_strict defect. Isolated action: 1 unreachable node; it is itself an implicit end (so not a trap) and does not reach a stop. Reconnect, restore exit, labels: no defect (first versions as for unreachable / closed loop)."],
 ["Relation to round 6", "Round 6 stated FR and BR with only stop counting as an end. That BR corresponds to the script's BR_strict; FR is identical. Under the script's primary BR, the closed loop (ending in kill) and the isolated action (an implicit end) are not traps by definition — they are reported as a BR_strict defect and as an implicit end respectively."],
]
sheet("README", ["Item", "Detail"], readme, [22, 140], first=True)
summ = []
for ch in dict.fromkeys(r["change"] for r in R["rows"]):
    s = [r for r in R["rows"] if r["change"] == ch]
    summ.append([ch, len(s), sum(r["ok"] for r in s), sum(r["any"] for r in s), sum(r["fr_def"] for r in s), sum(r["br_def"] for r in s),
                 sum(r["brs_def"] for r in s), sum(r["implicit"] for r in s), sum(r["fr_r6"] for r in s), sum(r["brs_r6"] for r in s)])
summ.append(["All", len(R["rows"])] + [sum(x[i] for x in summ) for i in range(2, 10)])
sheet("Summary", ["Change", "Mutants", "Exactly as expected (incl. first versions)", "Any defect (primary)", "FR defect", "BR defect (trap)", "BR_strict defect",
                  "Implicit end", "FR = round-6 FR", "BR_strict = round-6 BR"], summ, [60, 8, 14, 9, 8, 9, 9, 9, 9, 10])
comp = []
for r in R["rows"]:
    f = r["first"]
    comp.append([r["mid"], r["base"], r["change"], v4(f["exp"]) if f else "—", v4(f["obs"]) if f else "—", v4(r["exp"]), v4(r["obs"]),
                 yn(r["any"]), yn(r["fr_def"]), yn(r["br_def"]), yn(r["brs_def"]), yn(r["implicit"]), round(r["fr"], 4), round(r["br"], 4), round(r["brs"], 4),
                 r["r6_fr"], r["r6_br"], r["unreach"] or "—", "Yes" if r["ok"] else "NO"])
sheet("Comparison", ["Mutant", "Baseline", "Change", "First version: expected", "First version: observed", "Expected", "Observed", "Any defect", "FR defect",
                     "BR defect", "BR_strict defect", "Implicit end", "fr_prop", "br_prop", "br_strict_prop", "Round-6 FR (GED)", "Round-6 BR (GED, stop only)",
                     "Unreachable nodes", "Exactly as expected"], comp, [15, 13, 32, 30, 30, 30, 30, 8, 8, 8, 9, 8, 8, 8, 9, 9, 10, 36, 9], flag=(19,))
sheet("Initial sample", ["Diagram", "Parsed", "Nodes", "Any defect", "Implicit end", "BR_strict defect", "Parser repairs"],
      [[x["id"], yn(x["parse_ok"]), x["n"], yn(x["any_defect"]), yn(x["implicit"]), yn(x["br_strict"]), x["repairs"] or ""] for x in R["init"]], [13, 7, 7, 9, 9, 10, 26])
wb.save(config.out("6_frbr", "FRBR2_Baseline_vs_Mutants_Round6.xlsx")); print("saved")
