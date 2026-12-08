# CCov coding manual

You judge one condition of a user story against one diagram, shown as numbered nodes (n0, n1, ...) with their
types and labels, and the edges between them with their guard labels. The model that produced the diagram is
hidden; items are shuffled. Code `human_level` (0-3), `polarity_correct` (Y/N/NA) and the node ids you relied
on (`evidence_nodes`, e.g. "n4 n7"); enter your initials in `coder`.

## Levels
- **0 - not represented.** No node or guard expresses the condition's predicate.
- **1 - predicate represented.** Some node or guard expresses the predicate (same meaning; wording, synonyms,
  symbols such as ">" for "exceeds" and the opposite polarity are acceptable), but it does not control the flow
  as required for level 2.
- **2 - represented as control flow.**
  - Conditional (if/when/unless/once) and quantitative (up to N, beyond, exceed ...) conditions: a decision
    (if/elseif/switch/while/repeat condition) tests the predicate and has an alternative path. For when/once an
    event node that triggers the requested behaviour also counts.
  - Temporal conditions (before/after/upon/during/until): the event and the requested behaviour are on a common
    path.
- **3 - controls the requested behaviour.** Conditional/quantitative: the requested behaviour lies on the branch
  the condition selects (not on every path), or follows the triggering event. Temporal: the order is correct
  (before: behaviour precedes the event; after/upon: follows it; during/until: within or bounded by it).
A higher level implies the lower ones. If the predicate appears only with the wrong meaning, code 0.

## Polarity
`polarity_correct` = Y if the behaviour is on the branch where the predicate holds as the story requires
(e.g. "unless payment is made" -> restriction on the "not paid" branch), N if on the opposite branch, NA for
levels 0-1 or temporal conditions.

## Examples
- Story "notify users when a reserved book becomes available"; diagram: decision "Book available?" -[yes]->
  "Send notification", -[no]-> "Wait" => level 3, polarity Y.
- Same story; diagram has only an action "Check book availability" followed by "Send notification" on every path
  => level 1.
- Story "invite up to 15 estimators"; decision "Invitees < 15?" with an alternative path, "Send invitation" on
  the yes branch => level 3 ("< 15" expresses the bound).
- Story "approve ads before publication"; "Approve ad" precedes "Publish ad" => level 3; "Publish ad" precedes
  "Approve ad" => level 2.

## Procedure
Code independently; do not discuss items before both coders finish. A second coder codes the rows with
`double_code = Y` (save as a separate file). Disagreements are reported; for validation only agreed items and
single-coded items are used.
