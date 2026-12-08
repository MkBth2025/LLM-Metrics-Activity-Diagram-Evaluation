# CCov methodology

## Inventory
Goal clause ("I want / need / would like ..." up to "so that"). Conditions: adverbial clauses introduced by
if/when/whenever/unless/once/until/as soon as (spaCy dependency parse; coordinated verb phrases that are new
requested actions are excluded), temporal/constraint prepositional phrases (before/after/upon/during/until/
beyond/unless; pattern based), quantitative bounds (up to N, more/less than N, at least/most N, maximum/minimum
N, exceed ...). Each condition is linked to the requested behaviour of the verb it modifies (RAC requirement, or
that verb with its object). Polarity is negative for "unless" and explicit negation. Stories without conditions
are not eligible. Rationale ("so that") clauses are ignored.

## Automatic levels
Evidence units: each decision (condition label plus outgoing guard labels; "alternative" = at least two distinct
successors) and each action. Predicate score = weighted share of the condition's content words found in a unit:
exact WordNet-normalised word 1, WordNet noun synonym / shared derivation / comparator word-symbol match (exceed
~ ">", up to ~ "<=") 0.8; numbers weigh double and must appear literally. Represented if score >= 0.5.
L1: some unit represents the predicate. L2/L3 as in CODEBOOK.md: decision with alternative (L2) and requested
behaviour (RAC matching, score >= 0.5) only on some branches of that decision (L3); for when/whenever/once an
event node from which the behaviour is reachable gives L3; temporal: event and behaviour on a common path (L2) in
the correct order (L3).

## Outcomes
Diagram level (eligible stories): CCov = share of conditions with level >= 2 (primary); L1+ rate; L3 rate
(conditions with an identifiable behaviour); graded = mean level / 3; chance-corrected CCov = (CCov - b)/(1 - b),
b = mean CCov of different-story pairs. Diagrams without a graph score 0 (primary) or are excluded
(sensitivity). Condition-level rates by kind are reported descriptively.

## Validation
Inventory review sheet (keep / correct / add, as in RAC) -> extraction precision and recall. Annotation sheet:
blinded, shuffled, stratified by model x automatic level; 30% flagged for double coding. Reported: inter-coder
quadratic weighted kappa on levels and Cohen's kappa for L>=1, L>=2, L>=3; agreement of automatic levels with the
human consensus (weighted kappa with bootstrap CI, per-level kappa, automatic vs human L2+ rates) and the
automatic-minus-human difference by model (differential error check).

## Inference
Story-cluster percentile bootstrap CIs; matched Friedman / Wilcoxon (Pratt) on story-level means in three families,
Holm within family, Kendall's W and matched rank-biserial r; GEE (Gaussian, identity, exchangeable, robust SEs,
story clusters, sum-to-zero coding) with and without log(nodes). Sensitivity: predicate threshold 0.4 / 0.6,
failures excluded, L1 and L3 outcomes, conditional/quantitative only.
