# WF-net methodology

## Graph and net
Control-flow graph from the shared GED-2.0 parser (no syntax-based exclusions) with the flows still open at the
end of the text. Petri net: source place i; one place per graph edge (parallel edges kept); entry transitions
i -> start (one per explicit start: alternative entries; the first statement if start is omitted); action,
decision, merge, loop entry and connector nodes: one transition per (incoming, outgoing) place pair; fork: one
transition per incoming place producing a token on every outgoing place; join: one transition consuming all
incoming places; stop/end: activity-final transitions; kill/detach, open flow ends and non-terminal nodes without
successors: flow-final transitions; a node without incoming edges gets an input place that is never marked.

## Semantics
- UML (primary): firing an activity final yields the final marking [o] whatever other tokens exist (cancellation);
  a flow final removes its token; completed markings are [o] and the empty marking.
- Classical WF-net (sensitivity): activity and flow finals put a token in o; the only completed marking is [o];
  any reachable marking with o and another token is improper completion.

## Soundness
WF structure: every node lies on a path from the entry to an end (graph reachability, identical to the FR/BR
analysis). Option to complete: a completed marking is reachable from every reachable marking (deadlocks: markings
without enabled transitions that are not completed; livelocks: other markings from which completion is
unreachable). Proper completion: no marking contains o with another token (classical). No dead transitions: every
transition fires in some reachable marking. Sound = all criteria hold. The full reachability graph is built
breadth-first; if it exceeds 200,000 markings or 50 tokens the diagram is inconclusive (reported separately;
excluded from rates, counted as unsound in a sensitivity analysis). Guards are ignored (free choice, fairness).

## Outcomes and inference
Primary: not sound under UML semantics (parse failure = not sound). Secondary: not sound under classical
semantics; each criterion; cancellation used. Sensitivity: parse failures excluded; repaired diagrams counted as
unsound; repaired diagrams excluded; inconclusive counted as unsound. Rates with exact Clopper-Pearson and
story-cluster bootstrap CIs; matched Friedman / Wilcoxon (Pratt) on story-level rates (Holm within family,
Kendall's W, rank-biserial r); GEE linear-probability models for model, temperature and interaction.
