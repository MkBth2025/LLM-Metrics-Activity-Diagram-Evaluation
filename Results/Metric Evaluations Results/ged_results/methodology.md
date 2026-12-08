# GED methodology

## Graph representation
Each diagram becomes a directed attributed multigraph.
Nodes: start, stop (stop/end), terminate (kill/detach), action (label), decision (condition
label; if/elseif/while/switch/repeat-while), merge (endif/endswitch/end merge, only when at least
two flows converge), loop_entry (repeat), fork, join (end fork/end split), connector (goto/label/
connector circles). Edges: control flows labelled with branch guards (then/else/is/not/case labels)
and arrow labels. `elseif` chains are cascaded decisions; `while` has a back edge to its decision;
`repeat` has a back edge from its repeat-while decision to the loop entry (through the `backward`
action if present); `break` leaves the innermost loop. Unclosed structures are implicitly closed at
the end of the diagram (as PlantUML does), orphan closers are ignored; both are logged as warnings.
Presentation (notes, titles, legends, styles, skinparams, colours) is ignored; swimlanes are stored
as node attributes but carry no cost. Lexical failures (unterminated activity/note/comment/condition,
unresolved preprocessing, legacy syntax, missing or multiple blocks) mean no graph can be built.

## Edit costs
Node insertion/deletion = 1; substitution = 1 if types differ, else 0 (structural variant) or the label
distance for action/decision/connector nodes (label-aware variants). Edge insertion/deletion = 1;
substitution = 0 (structural) or the guard-label distance; parallel edges are matched by minimum-cost
assignment. Label distance (primary, `full`): 1 − Dice coefficient of stemmed content-word sets (stop-words
removed). Sensitivity (`full_char`): 1 − mean of SequenceMatcher ratios in both directions. Both are
lexical, not semantic. Normalised similarity = 1 − GED / (|V1| + |V2| + |E1| + |E2|) ∈ [0, 1].

## Computing GED
1. Upper bounds: candidate edit paths from the BRANCH assignment, the node-cost assignment, a
   Needleman–Wunsch alignment of the node sequences and random starts, each refined by IPFP on the
   quadratic-assignment formulation f(X) = <C, X> − 2<A1, X A2 Xᵀ> (Bougleux et al., 2017). Every
   candidate is scored exactly under every variant (shared pool), so struct ≤ label-aware always holds.
2. Lower bounds: BRANCH (Blumenthal & Gamper, 2018) and node-assignment + |E1 − E2|.
3. Exact solution: mixed-integer program (F2 formulation, Lerouge et al., 2017, for directed multigraphs)
   solved by HiGHS with a time limit; the incumbent joins the pool and the dual bound tightens the
   lower bound. Structural lower bounds are rounded up to integers.
4. Identity: zero cost certifies identity; otherwise VF2 isomorphism decides when the lower bound is 0.
A pair is *certified* when upper and lower bound coincide (up to HiGHS' relative MIP gap of 1e-4);
then the reported value is the exact GED.
Optional validation recomputes the structural GED of small pairs with NetworkX A*.

## Chance correction
For each model × temperature, K different-story pairs (run 1 of story a vs run 2 of story b, a ≠ b; the
same story pairs for every model) give a baseline similarity b. Chance-corrected similarity =
(s − b) / (1 − b). AUC = P(same-story s > different-story s), ties counted ½.

## Outcomes and inference
Primary: chance-corrected structural and label-aware similarity. Secondary: raw similarities and exact
identity rates. Parse failures: similarity 0 (worst case) in the primary analysis, excluded in sensitivity.
CIs: story-cluster percentile bootstrap. Matched Friedman / Wilcoxon (Pratt) tests on story-level means
in three families (models pooled, models within temperature, temperatures within model), Holm-adjusted
within family, with Kendall's W and matched rank-biserial r. GEE (Gaussian, identity link,
exchangeable, robust SEs, story clusters, sum-to-zero coding) for model, temperature and their
interaction, with and without log(graph size).
Sensitivity: failures excluded; lower-bound (optimistic) distances; character label costs; certified pairs.
