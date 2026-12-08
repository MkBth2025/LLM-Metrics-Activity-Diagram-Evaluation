# FR/BR methodology

## Graph
Control-flow multigraph from the shared GED-2.0 parser (start, stop, terminate = kill/detach, action,
decision, merge, loop_entry, fork, join, connector). No syntax-based exclusions; only lexical failures
(e.g. an unterminated activity) prevent a graph.

## Definitions
Entry = all explicit start nodes, or the first statement if start is omitted (PlantUML semantics).
Ends = explicit terminations (stop/end, kill/detach) plus implicit ends: flows still open when the diagram
text ends (connected to a virtual END node that is not counted as a diagram node) and non-terminal nodes
without successors.
- FR defect: some node is not reachable from the entry. n_unreachable counts such nodes.
- BR defect (trap): some node cannot reach any end. n_trap counts such nodes.
- Any defect (primary): FR or BR defect.
- Implicit end: some flow ends without stop/end/kill/detach (secondary; not a reachability defect).
- BR_strict defect: some node cannot reach an explicit stop/end (sensitivity; conflates implicit ends,
  kill/detach and traps).
- Proportions: FR = reachable from entry / nodes; BR = can reach an end / nodes; live = both / nodes.
  They depend on diagram size (one dead node is 10% of a 10-node diagram but 2% of a 50-node one) and are
  secondary.
Which PlantUML defects produce which graph defect (verified in the self-tests): statements after stop,
end, kill or detach, after an if/switch whose branches all terminate, or after a goto -> FR; a goto
cycle without exit -> BR; a diagram or branch ending without stop -> implicit end. While/repeat loops
always have an exit edge, so they never create traps.
Repairs: the parser implicitly closes unclosed structures and ignores orphan closers/branches (as
PlantUML does). Diagrams with such repairs are flagged (`repairs`); sensitivity counts them defective.
Parse failures: defective in the primary analysis, excluded in sensitivity.

## Inference
Rates with exact Clopper-Pearson CIs (diagram level) and story-cluster percentile bootstrap CIs.
Matched Friedman / Wilcoxon signed-rank (Pratt) tests on story-level defect rates in three families
(models pooled over temperature, models within temperature, temperatures within model), Holm-adjusted
within family, with Kendall's W and matched rank-biserial r. GEE linear-probability models (Gaussian,
identity, exchangeable, robust SEs, story clusters, sum-to-zero coding) for model, temperature and their
interaction, with and without log(nodes); logistic models are not used because zero-defect cells make
them non-estimable. Optional convergent validity: agreement of FR defects with DMC unreachable statements.
