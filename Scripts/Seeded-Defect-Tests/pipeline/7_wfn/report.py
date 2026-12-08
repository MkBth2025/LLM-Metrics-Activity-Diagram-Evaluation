"""Round 7 (workflow soundness): write results/7_wfn/WFN_Baseline_vs_Mutants_Round7.xlsx.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json
import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter
R = json.load(open(config.out("7_wfn", "wfn_results.json")))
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
            if v in ("Yes", "NO", "No"):
                row[0].fill = PatternFill("solid", fgColor="C6EFCE" if v == "Yes" else "F8CBAD")
    ws.freeze_panes = "B2"; ws.auto_filter.ref = ws.dimensions
NAMES = ("WF structure", "option to complete", "proper completion", "no dead transitions", "sound")
fmt = lambda v: "; ".join(f"{n} {'✓' if x else '✗'}" for n, x in zip(NAMES, v)) if v else "—"
r7f = lambda v: "; ".join(f"{n} {'✓' if x else '✗'}" for n, x in zip(NAMES[1:4], v))
readme = [
 ["What was run", "analyse_diagram() and the self-test of the uploaded wfn_analysis.py (WFN-2.0), unmodified, with the uploaded GED parser. The script loads a shared FR/BR module that provides load_ged_module, reachability(g, open_flows) (with fr_defect / br_defect) and repairs_in(); the uploaded fr_br_analysis.py has none of these, so a minimal module was written to the WFN docstring's specification (WF structure = every node on a path from the entry to an end; ends = activity finals and flow finals: kill/detach, nodes without successors, flows open at the end of the text). The script's own self-test passed with it. The statistics section needs two runs per story at three temperatures and was not executed."],
 ["Semantics", "UML (primary): an activity final (stop) completes the activity and cancels other tokens; a flow final (kill/detach, open end) consumes its token; completed = sink marked or no token left. Classical (sensitivity): every final puts a token in the sink; only [o] is proper. Sound = WF structure ∧ option to complete ∧ proper completion ∧ no dead transitions."],
 ["Expected responses", "Derived from the script's documented semantics before running, for both semantics (Expected sheet). Deadlock: UML — option fails; classical — option and proper completion fail (the detached alternative puts a token in the sink while the join still waits). Token in the sink while another remains (fork … end merge): UML — sound, because the first token to reach stop cancels the other (cancellation used); classical — option and proper completion fail. Never-enabled transition: WF structure and no-dead fail under both. Repair, sequential insertion, labels: sound under both; labels leave places, transitions and markings unchanged; insertion adds one place and one transition."],
 ["Comparison with round 7", "Round 7 recorded the outcomes of option to complete, proper completion and no dead transitions under the baseline pipeline's classical mapping, in which stop and end put a token in the sink but kill/detach do not. That mapping agrees with the script's UML verdict for deadlocks and with both semantics for never-enabled transitions, repairs, insertions and labels. For the merge construct it agrees with neither: UML treats it as sound (cancellation), and the script's classical semantics also fails option to complete, because a marking holding a sink token is terminal."],
 ["Initial sample", f"All {len(R['init'])} diagrams (100 originals incl. the original S095-GRK, plus S095-GRK-R1) parse; all are sound under both semantics. The original S095-GRK needed a parser repair (orphan 'repeat while')."],
]
sheet("README", ["Item", "Detail"], readme, [24, 140], first=True)
exp_rows = []
seen = {}
for r in R["rows"]:
    seen.setdefault(r["change"], r)
for ch, r in seen.items():
    exp_rows.append([ch, fmt(r["e_uml"]), fmt(r["e_cl"]), r7f(r["r7"]) if ch != "Repair the synchronization or connection responsible for the verified failure" else r7f(r["r7"]) + " (repaired)"])
sheet("Expected", ["Change", "Expected under UML semantics", "Expected under classical semantics", "Round-7 recorded outcome (baseline mapping)"], exp_rows, [52, 60, 60, 50])
summ = []
for ch in seen:
    s = [r for r in R["rows"] if r["change"] == ch]
    summ.append([ch, len(s), sum(r["ok"] for r in s), sum(r["m_uml"][4] for r in s), sum(r["m_cl"][4] for r in s), sum(r["r7_vs_uml"] for r in s), sum(r["r7_vs_cl"] for r in s)])
summ.append(["All", len(R["rows"]), sum(r["ok"] for r in R["rows"]), sum(r["m_uml"][4] for r in R["rows"]), sum(r["m_cl"][4] for r in R["rows"]),
             sum(r["r7_vs_uml"] for r in R["rows"]), sum(r["r7_vs_cl"] for r in R["rows"])])
sheet("Summary", ["Change", "Mutants", "Exactly as expected (both semantics; failing versions; net sizes)", "Sound under UML", "Sound under classical",
                  "Round-7 outcome = script UML", "Round-7 outcome = script classical"], summ, [55, 8, 16, 9, 10, 11, 11])
comp = []
for r in R["rows"]:
    comp.append([r["mid"], r["base"], r["change"], r["repaired"], fmt(r.get("f_uml")), fmt(r.get("f_cl")), fmt(r["e_uml"]), fmt(r["m_uml"]), fmt(r["e_cl"]), fmt(r["m_cl"]),
                 "Yes" if r["cancel"] else "No", f"places {r['net'][0]}→{r['net'][1]}, transitions {r['net'][2]}→{r['net'][3]}, UML markings {r['net'][4]}→{r['net'][5]}",
                 f"UML deadlock markings {r['witness']['uml_deadlocks']}, UML livelock markings {r['witness']['uml_livelocks']}, classical improper markings {r['witness']['cl_improper']}, dead nodes {r['witness']['dead_nodes']}",
                 r7f(r["r7"]), "Yes" if r["r7_vs_uml"] else "No", "Yes" if r["r7_vs_cl"] else "No", "Yes" if r["ok"] else "NO"])
sheet("Comparison", ["Mutant", "Baseline", "Change", "Repaired failure", "Failing version: UML", "Failing version: classical", "Expected UML", "Observed UML",
                     "Expected classical", "Observed classical", "Cancellation used (UML)", "Net sizes", "Witnesses", "Round-7 recorded outcome",
                     "Round 7 = script UML", "Round 7 = script classical", "Exactly as expected"],
      comp, [15, 13, 30, 22, 40, 40, 40, 40, 40, 40, 9, 30, 40, 40, 9, 9, 9], flag=(15, 16, 17))
sheet("Initial sample", ["Diagram", "Parsed", "UML", "Classical", "Parser repairs", "Places", "Transitions", "UML markings"],
      [[x["id"], "Yes" if x["parse_ok"] else "No", fmt(x["uml"]), fmt(x["classical"]), x["repairs"], x["places"], x["trans"], x["markings"]] for x in R["init"]],
      [13, 7, 60, 60, 24, 7, 9, 9])
wb.save(config.out("7_wfn", "WFN_Baseline_vs_Mutants_Round7.xlsx")); print("saved")
