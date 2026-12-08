# DMC methodology

## Unit of analysis
Each workbook cell is one diagram (model x story x temperature x run). Each pair of runs
(model x story x temperature) is one reproducibility unit. Stories are the independent
blocks/clusters for all inference.

## Extraction
Exactly one `@startuml ... @enduml` block must be present. Markdown fences and prose outside
the block are recorded (data quality) and ignored. Missing or multiple blocks are parse failures.

## Decision structures (UML decision node + its merge node)
| Structure | Opens | Branches | Closes (merge) | Decision nodes |
|---|---|---|---|---|
| if | `if (c) then (l)` | `elseif`/`else if`, `else` | `endif` / `end if` | 1 + number of elseif |
| switch | `switch (c)` | `case (x)` | `endswitch` (`end switch` accepted with a warning) | 1 |
| while | `while (c)` | – | `endwhile` / `end while` | 1 |
| repeat | `repeat` (merge) | – | `repeat while (c)` (decision) | 1 |

`fork`/`split` are concurrency constructs (fork/join), not decisions. They are tracked only so that
nesting is evaluated correctly and are reported separately.

## Lexical shielding
Activity labels (`:...;` and the other PlantUML activity terminators `| < > / \ ] }`), arrow labels,
notes, comments, titles/legends, styles, skinparams and swimlane names are consumed as opaque text,
so control words inside them never create structure. An activity ends at its first `;` (or at a
line ending in another terminator); trailing text such as `as alias` or `[[link]]` is ignored with a
warning. PlantUML itself only accepts a terminator at the end of a line, so such diagrams can be
DMC-consistent as written yet rejected by PlantUML; they are captured by the strict sensitivity
analysis and listed in the scanner-validation output. Unresolved preprocessing (`!include`, `!define`,
...), unterminated activities/notes/comments/conditions and legacy `(*)` syntax are parse failures,
because the control structure cannot be determined.

## Within-diagram DMC
Each decision structure is classified as:
- **well-formed**: closed by its own merge in correct nesting order, valid branch order, merge not dead;
- **unclosed**: never closed (PlantUML often closes it implicitly, but the merge is missing in the source);
- **misnested**: implicitly terminated because an enclosing structure was closed (or branched) first.

Additional violations:
- **orphan closer**: a merge (`endif`, `endwhile`, `endswitch`, `repeat while`) without its opener;
- **orphan branch**: `elseif`/`else`/`case` outside a matching structure, or `backward` outside a `repeat`;
- **branch order**: duplicate `else`, `elseif` after `else`, or `switch` without any `case`;
- **dead merge**: a merge with in-degree 0 (every branch ends in `stop`/`end`/`kill`/`detach`/`break`,
  and an `if` has an explicit `else`) followed by further executable statements, which are unreachable.

Merge in-degree for well-formed structures: `if` = non-terminating branches + 1 if there is no `else`
(implicit false path); `switch` = non-terminating cases; loops always have a reachable merge.
Descriptive (not violations): **redundant merge** (in-degree 1) and **terminal merge** (in-degree 0 with
nothing executable after it).

**DMC-consistent diagram**: zero violations of the six types above.
**DMC score** = well-formed structures / (structures + orphan closers + orphan branches); undefined for
diagrams without decision constructs. Parse failures: consistent = False and score = 0 in the primary
analysis; excluded in the sensitivity analysis.

## Between-run DMC reproducibility
The decision-merge skeleton is the ordered token sequence
IF, ELIF, ELSE, ENDIF, SWITCH, CASE, ENDSWITCH, WHILE, ENDWHILE, REPEAT, REPEATWHILE, TERM
(TERM = flow termination, which determines merge reachability).
- **Skeleton similarity** = 1 − Levenshtein(run1, run2) / max(len); two empty skeletons = 1. It is
  length-normalised, so it does not mechanically penalise larger diagrams.
- **Exact skeleton match**.
- **Consistency concordance**: both runs agree on DMC consistency.
- **Count reproducibility**: absolute and relative differences in decision structures and decision
  nodes; Krippendorff's interval alpha per model x temperature with story-cluster bootstrap CIs.
Pairs with a parse failure: similarity 0 (primary) or excluded (sensitivity).

## Inference
- 95% CIs: story-cluster percentile bootstrap (the same resamples for all groups).
- Matched tests on story-level means, three families per outcome: models pooled over temperature
  (Friedman k = 5), models within each temperature, temperatures within each model (Friedman k = 3).
  Pairwise Wilcoxon signed-rank tests (Pratt zero handling) for every pair, with Holm adjustment
  across all pairwise tests in a family and across all omnibus tests in a family. Effect sizes:
  Kendall's W and matched-pairs rank-biserial r.
- GEE (Gaussian family, identity link, exchangeable, robust SEs, story clusters, sum-to-zero coding) for model,
  temperature and model x temperature, with and without adjustment for diagram size. For binary
  outcomes this is a linear probability model, chosen because cells with 0% or 100% violations make
  logistic models non-estimable. If a model has no variation in an outcome, the robust covariance is
  rank-deficient and Wald df equal the estimable rank.
- Primary outcomes: DMC-consistent share (diagram level) and skeleton similarity (pair level).
  Secondary: DMC score, exact skeleton match, consistency concordance, count alpha.

## Sensitivity analyses
1. Parse failures excluded instead of scored as failures.
2. If a PlantUML jar is supplied: "strict" consistency = DMC-consistent AND accepted by PlantUML.
