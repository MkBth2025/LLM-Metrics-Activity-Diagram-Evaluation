# RAC methodology

## Requirement inventory (one per story, shared by all diagrams)
Goal clause = text after "I want / need / would like / wish / expect (to)" up to "so that" / "in order to" /
"so I can"; a leading "be able to" is removed. Rationale ("so that ...") requirements are extracted the same way
but are NOT required (secondary outcome only).
Rules, applied with spaCy en_core_web_sm: clause-level coordination is split into verb phrases when the next
segment is itself a verb phrase; leading verb lists ("create, update, and delete X") are distributed over the
shared object; verb-initial clauses are parsed as "I <clause>"; NP-initial clauses as "I want <clause>" (object
control: "the system to display X", "events to be recorded", "items to be searchable" -> search items), with a
regular-expression fallback "<NP> to [be] <verb>"; wrapper verbs (allow, enable, let, help, know, ensure, ...)
defer to their complement; shared objects are distributed to coordinated verbs; coordinated objects form separate
requirements; pronoun objects are replaced by the verb's prepositional object; intransitive control verbs take
their subject as patient ("items to unlock"); light verbs and verb-less goals yield nominal requirements; a
story with no extractable action falls back to its first noun phrase (flagged). Each requirement = verb lemma +
object head noun + content-word modifiers (WordNet-normalised).

## Candidates
Action labels and decision conditions of the diagram graph (shared GED-2.0 parser).

## Matching
Verb evidence of a label (best over its words): 1.0 same lemma; 0.9 derivationally related noun/adjective of the
same verb (validation, searchable); 0.8 WordNet synonym (first three verb senses) or same group in a documented
user/system perspective table (e.g. view ~ display, receive ~ send/notify/display, submit ~ enter/save). Nominal
requirements need no verb. Object coverage: head noun weight 0.6 and modifiers share 0.4 (head alone 1.0 when
there are no modifiers); exact lemma 1, WordNet noun synonym or shared derivation (recommended ~ recommendation) 0.8. Score = verb evidence × object coverage. Blocks:
an opposite verb in the label (create/delete, approve/reject, ...) without the required verb; a negation mismatch
in action labels. A requirement is covered when its best candidate scores ≥ τ (default 0.5).

## Outcomes
Per diagram: RAC = covered / goal requirements (primary); graded RAC = mean best score; FCR = all covered;
chance-corrected RAC = (RAC − b)/(1 − b) with b the mean RAC of different-story pairs (same model and
temperature, run 1 diagrams vs another story's requirements; identical story pairs for all models); rationale
coverage (secondary). Diagrams without a graph score 0 (primary) or are excluded (sensitivity).

## Validation
`inventory_review_sheet.csv`: reviewers mark each automatic requirement keep Y/N, may correct verb/object, and
add missing requirements (NEW rows). With --inventory-review the reviewed inventory is used and extraction
precision (kept / reviewed) and recall (kept / (kept + added)) are reported.
`match_annotation_sheet.csv`: stratified (model × score band), model-blinded sample of requirement-diagram
decisions with all diagram labels; reviewers enter human_covered Y/N. With --match-annotations (and the key file
written next to it) accuracy, precision, recall, F1 and Cohen's kappa are reported for the threshold grid with
bootstrap CIs, plus a held-out check (threshold chosen on one random half, evaluated on the other).
Thresholds must not be chosen by model ranking. Recommended order: (1) review the inventory, (2) rerun with
--inventory-review, (3) annotate the match sample written by that run, (4) rerun with both files.

## Inference
Story-cluster percentile bootstrap CIs; matched Friedman / Wilcoxon (Pratt) on story-level means in three
families, Holm within family, Kendall's W and matched rank-biserial r; GEE (Gaussian, identity, exchangeable,
robust SEs, story clusters, sum-to-zero coding) for model, temperature and interaction, with and without
log(number of candidate labels). Sensitivity: τ ∈ {0.4, 0.6, 0.7}; no perspective table; action labels only;
failures excluded; graded RAC.
