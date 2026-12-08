"""Step 0c: write the baseline workbook results/0_baselines/Diagram_Baselines.xlsx from tables.json.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import json
from collections import defaultdict, Counter
import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter

T = json.load(open(config.out("0_baselines", "tables.json")))
wb = openpyxl.Workbook()
HDR = PatternFill("solid", fgColor="D9E1F2")
FLAG = {"Missing": "F8CBAD", "Ambiguous": "FFE699", "No": "F8CBAD", "Not assessed": "D9D9D9"}


def sheet(title, header, rows, widths, flag_cols=(), first=False):
    ws = wb.active if first else wb.create_sheet(title)
    ws.title = title
    ws.append(header)
    for r in rows:
        ws.append(r)
    for row in ws.iter_rows():
        for c in row:
            c.font = Font(name="Arial", size=10, bold=(c.row == 1))
            c.alignment = Alignment(wrap_text=True, vertical="top")
    for c in ws[1]:
        c.fill = HDR
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for ci in flag_cols:
        for row in ws.iter_rows(min_row=2, min_col=ci, max_col=ci):
            v = str(row[0].value or "")
            for k, col in FLAG.items():
                if v == k or v.startswith(k + " "):
                    row[0].fill = PatternFill("solid", fgColor=col)
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = ws.dimensions
    return ws


# ------------------------------------------------------------------ README
readme = [
 ["Scope", "Baselines for all diagrams of the 20 sampled stories (10 with explicit conditions, 10 without; 5 models each = 100 diagrams) "
           "and the 5 fork/join stories (25 diagrams). Two originals do not parse in PlantUML and have documented repaired copies (-R1), giving 127 rows."],
 ["Diagram ID", "S = 20-story sample, F = fork/join sample; then story number (first-appearance order in the ChatGPT file, as in earlier work) and model "
                "(GPT, CLA, DSK, GEM, GRK). -R1 marks a documented repaired copy. Node IDs are <DiagramID>.Nnn and edge IDs <DiagramID>.Enn, numbered in "
                "source order, so they are stable for the same PlantUML text."],
 ["Source", "Original file, sheet 'Reordered', Excel row, column B (T 0.0). Occurrence says whether the diagram is the story's 1st or 2nd T 0.0 row "
            "(the fork/join sample used the 2nd occurrence where the 1st had no fork/join)."],
 ["Requirements", "Required actions (A) and conditions (C) come from the story's meaning. Basis = Explicit (stated), Explicit (so-that clause) or Implied "
                  "(necessarily entailed). Conditions follow the earlier classification of the stories; a story without explicit conditions has none, so every "
                  "decision in its diagrams is generated."],
 ["Coverage statuses", "Covered = an exact diagram label expresses the requirement. Covered (trigger action, not a decision) = a condition appears only as "
                       "the triggering step. Ambiguous = related labels exist but do not clearly express the requirement. Missing = nothing expresses it. "
                       "Labels are copied exactly from the source (\\n line breaks shown as spaces), and every label was checked against the parsed nodes."],
 ["Generated decisions", "Each decision is classified as representing a required condition, as implementing a check implied by a required action "
                         "(e.g. a purchase-limit test), or as generated and not required by the story. A generated decision is not counted as a required condition."],
 ["Graph normalisation", "if/elseif: one Decision per test; a Merge at endif only when 2 or more branches continue (as PlantUML draws). while: loop-entry "
                         "Merge + Decision. repeat: Merge at loop start, Decision at loop end; backward actions sit on the loop-back edge. break: edge to the "
                         "point after the loop. fork/end fork: Fork + Join (the Join receives only continuing branches). stop/end: Final. A flow that reaches "
                         "@enduml without stop/end stays open (no final node)."],
 ["Reachability", "Forward: nodes not reachable from Start. Backward: nodes with no path to an explicit Final node. Dead ends: non-final nodes with no "
                  "outgoing edge, or flows still open at @enduml."],
 ["Petri-net conversion", "Each edge becomes a place, plus a source place i and a sink place o. Start: i → out. Action: one transition. Decision: one "
                          "transition per outgoing branch (XOR-split). Merge: one transition per incoming edge (XOR-join). Fork: one transition producing all "
                          "branches. Join: one transition consuming all incoming branches. Final: one transition per incoming edge, into o. Open flows feed "
                          "dead-end places (stuck_*)."],
 ["Petri-net analysis", "Full reachability graph from marking [i]. Reported: reachable markings, safeness, option to complete (o can always be marked), "
                        "proper completion (whenever o is marked, nothing else is), dead transitions, dead markings and classical soundness (all of these). "
                        "Soundness is never inferred from the picture. 'Covered items executable' lists covered requirements whose nodes fire on at least "
                        "one run that can still complete."],
 ["Semantics note", "The classical workflow-net reading treats stop/end as the end of one flow. Under UML activity-final semantics a stop also terminates "
                    "any other running branch; this matters only for F076-DSK (a fork with no join)."],
 ["Removal baselines", "Planned removal target = the story's primary action (marked in Requirements). If it is missing or ambiguous in a diagram, that "
                       "baseline is not used to test its removal: another covered action of the same story is chosen. If no required action is covered, "
                       "the diagram is not used as a removal baseline and other baselines of the same story are named. Non-parsing originals are replaced by "
                       "documented repaired copies."],
 ["Node-type paths", "For the 5 fork/join stories: every edge-simple path (no edge used twice, so each loop body is traversed at most once) from Start to "
                     "a Final node or to an open end, written as node types with runs compressed (Action×3). Each path through a Fork follows one branch. "
                     "Listed per diagram and as the union per story."],
]
sheet("README", ["Item", "Definition / method"], readme, [24, 140], first=True)

# ------------------------------------------------------------------ Summary per diagram
cov = defaultdict(list)
for r in T["cov"]:
    cov[r[0]].append(r)
dec = defaultdict(list)
for r in T["dec"]:
    dec[r[0]].append(r)
struct = {r[0]: r for r in T["struct"]}
petri = {r[0]: r for r in T["petri"]}
rem = {r[0]: r for r in T["rem"]}
inv = {r[0]: r for r in T["inv"]}
summ = []
for did in [r[0] for r in T["inv"]]:
    i = inv[did]; rows = cov[did]
    acts = [r for r in rows if r[3] == "Action"]; conds = [r for r in rows if r[3] == "Condition"]
    okA = sum(r[5].startswith("Covered") for r in acts); okC = sum(r[5].startswith("Covered") for r in conds)
    issues = [f"{r[2]} {r[5].lower()}" for r in rows if r[5] in ("Missing", "Ambiguous")]
    s = struct[did]; p = petri[did]; m = rem[did]
    if s[1] == "":
        summ.append([did, i[2], i[4], i[12], "—", "—", "Not assessed (does not parse)", "", "", "", "", "", "", "", "", m[6][:120]])
        continue
    req_d = sum(r[3].startswith("Represents") for r in dec[did])
    summ.append([did, i[2], i[4], i[12], f"{okA}/{len(acts)}", f"{okC}/{len(conds)}" if conds else "n/a (none required)",
                 "; ".join(issues) or "None", s[4], f"{req_d} / {s[4] - req_d}", s[5], s[6], s[7], s[10], s[11], p[9],
                 (m[3] + (" (alternative)" if m[3] not in ("None in this diagram", "—") and m[3] != m[1] else "")) if m[3] != "None in this diagram" else "Not a removal baseline"])
sheet("Summary", ["Diagram ID", "Story #", "Model", "Baseline status", "Required actions covered", "Required conditions covered",
                  "Missing / ambiguous items", "Decisions", "Decisions: required / generated", "Merges", "Forks", "Joins",
                  "Unreachable from start", "No path to explicit final", "Petri net sound", "Removal target"],
      summ, [13, 8, 10, 30, 11, 13, 30, 9, 13, 8, 7, 7, 16, 24, 9, 22], flag_cols=(15,))

sheet("Diagrams", ["Diagram ID", "Sample", "Story #", "User story", "Model", "Source file", "Sheet", "Excel row", "Column",
                   "Occurrence", "Story has explicit condition", "PlantUML rendering", "Baseline status"],
      T["inv"], [13, 18, 8, 50, 10, 34, 10, 8, 10, 22, 11, 34, 34])
sheet("Requirements", ["Story #", "User story", "Req ID", "Type", "Requirement", "Basis", "Primary removal target"],
      T["req"], [8, 50, 7, 10, 50, 18, 10])
sheet("Coverage", ["Diagram ID", "Story #", "Req ID", "Type", "Requirement", "Status", "Carried by node type", "Node IDs",
                   "Exact diagram label(s)", "Note"], T["cov"], [13, 8, 7, 10, 40, 22, 14, 26, 50, 50], flag_cols=(6,))
sheet("Decisions", ["Diagram ID", "Node ID", "Decision label", "Classification"], T["dec"], [13, 16, 50, 60])
sheet("Structure", ["Diagram ID", "Nodes", "Start", "Actions", "Decisions", "Merges", "Forks", "Joins", "Finals", "Directed edges",
                    "Unreachable from start (forward)", "No path to explicit final (backward)", "Dead ends / open flows", "Notes"],
      T["struct"], [13, 7, 6, 8, 9, 8, 7, 7, 7, 9, 22, 30, 20, 50])
sheet("Nodes", ["Diagram ID", "Node ID", "Type", "Label"], T["nodes"], [13, 16, 10, 80])
sheet("Edges", ["Diagram ID", "Edge ID", "From node", "To node", "Guard label"], T["edges"], [13, 16, 16, 16, 30])
sheet("Petri net", ["Diagram ID", "Places", "Transitions", "Reachable markings", "Safe (1-bounded)", "Option to complete",
                    "Proper completion", "Dead transitions", "Dead markings", "Classical soundness", "Final nodes and their predecessors",
                    "Covered required items executable on a completing run", "Covered items NOT executable", "Remarks"],
      T["petri"], [13, 7, 9, 10, 9, 9, 9, 16, 8, 10, 45, 18, 14, 55], flag_cols=(6, 7, 10))
sheet("Petri transitions", ["Diagram ID", "Transition", "Source node", "Pre-set (input places)", "Post-set (output places)"],
      T["trans"], [13, 26, 16, 34, 34])
sheet("Removal targets", ["Diagram ID", "Planned target", "Planned target status", "Chosen target", "Node IDs to remove",
                          "Exact label(s)", "Decision / rationale"], T["rem"], [13, 9, 13, 12, 30, 45, 70], flag_cols=(3,))
sheet("Repaired copies", ["Repair ID", "Original", "Original defect", "Change made", "Repaired PlantUML", "Renders", "Petri net sound"],
      T["rep"], [14, 12, 34, 60, 60, 8, 9])
sheet("Node-type paths", ["Story #", "Diagram ID", "Path #", "Node-type path (start → end)", "Nodes on path", "Passes a fork/join"],
      T["paths"], [8, 13, 7, 110, 9, 10])
sheet("Paths by story", ["Story #", "Path #", "Unique node-type path", "Diagrams containing it", "Diagram IDs", "Passes a fork/join"],
      T["spaths"], [8, 7, 110, 10, 40, 10])
wb.save(config.out("0_baselines", "Diagram_Baselines.xlsx"))
print("saved")
