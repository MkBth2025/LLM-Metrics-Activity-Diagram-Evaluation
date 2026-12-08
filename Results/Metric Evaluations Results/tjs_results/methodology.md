# TJS methodology

## Graphs
Diagrams are parsed with the shared parser of `ged_analysis.py` (GED-2.0): control-flow multigraphs with
node types start, stop, terminate, action, decision, merge, loop_entry, fork, join, connector.

## Trace semantics
Execution is a token game. A token entering an action emits that action's event; entering stop emits
END:stop, terminate (kill/detach) END:kill, and a node without successors END:dead_end. Start, decision,
merge, loop entry, fork, join and connector nodes are silent. A decision (or any node with several
successors other than a fork) passes its token to one successor; a fork passes one token to each successor;
a join waits until it has received one token per incoming edge. Concurrent tokens interleave in every order.
A trace is complete when no tokens remain; executions that deadlock or exceed the bound are discarded.
Loop bound: every node may be entered at most L + 1 times per execution, so each loop runs 0..L iterations
(primary L = 2; sensitivity L = 1). Both diagrams of a pair always use the same bound; if a diagram exceeds the
enumeration budget, the bound is lowered for the pair and recorded. Silent nodes are processed eagerly, a
partial-order reduction that does not change the set of visible traces.

## Events
An activity event is identified by the set of stemmed content words of its label (stop-words removed), i.e.
the lexical label model of the GED analysis. Label-free variant: every activity is the same event.
Similarity of two activity events = Dice coefficient of their word sets; events of different kinds = 0.

## Measures (per pair of runs)
- Soft bigram TJS (primary): event bigrams of all traces, with a begin marker, form a set per diagram.
  Fuzzy Jaccard = M / (|A| + |B| − M), M = maximum-weight one-to-one matching with bigram similarity =
  mean event similarity of its two positions. Equals the classical Jaccard index when similarities are 0/1.
- Exact bigram TJS: classical Jaccard over the bigram sets.
- Strict TJS: classical Jaccard over the sets of complete traces.
- Soft trace TJS: fuzzy Jaccard over complete traces, trace similarity = 1 − label-weighted Levenshtein
  distance / longer length; computed when both diagrams have at most 200 traces (coverage is reported).
- Label-free soft trace TJS: soft trace TJS with every activity identical (structure only). Label-free
  bigrams are not used: with silent gateways almost every diagram has the same three bigrams.

## Chance correction and inference
For each model × temperature, K different-story pairs (run 1 of story a vs run 2 of story b; the same story
pairs for every model) give a baseline b; chance-corrected TJS = (TJS − b) / (1 − b); AUC = P(same-story TJS >
different-story TJS), ties ½. Pairs without a trace language score TJS = 0 in the primary analysis and are
excluded in sensitivity. CIs: story-cluster percentile bootstrap. Matched Friedman / Wilcoxon (Pratt) tests on
story-level means in three families (models pooled over temperatures, models within temperature,
temperatures within model), Holm-adjusted within family, with Kendall's W and matched rank-biserial r.
GEE (Gaussian, identity link, exchangeable, robust SEs, story clusters, sum-to-zero coding) for model,
temperature and interaction, with and without log(mean distinct bigrams).
