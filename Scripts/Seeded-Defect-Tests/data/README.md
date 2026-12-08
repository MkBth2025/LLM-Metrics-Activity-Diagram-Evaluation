# Data

## `workbooks/`

These are the five generated-diagram workbooks, one per LLM: ChatGPT, Claude, DeepSeek,
Gemini and Grok.

- **Sheet:** `Reordered`.
- **Rows:** 300 rows, which is 150 user stories × 2 runs.
- **Columns:** `User Story`, then the PlantUML output at each temperature: `T 0.0`, `T 0.5`, `T 1.0`.

## `diagrams.json`

This file lists the diagrams used in the seeded defect tests. Each one is copied verbatim
from the workbooks. Each entry has these fields:

| Field | Meaning |
|---|---|
| `set` | `Sample20` (the 20-story sample: 10 stories with explicit required conditions and 10 without, × 5 models), or `ForkJoin5` (5 stories whose diagrams contain fork/join) |
| `num` | story number, as used in the diagram IDs (S012-GPT = story 12, ChatGPT) |
| `story` | user story text |
| `model` | LLM |
| `file`, `row` | source workbook and Excel row (column `T 0.0`) |
| `gen` | which generation was taken. Usually the first T 0.0 run. For `ForkJoin5`, the second run replaces the first when the first has no fork/join. |
| `code` | PlantUML code, unchanged (some generations are wrapped in a Markdown code fence) |
| `cond` | `Yes`/`No`: whether the story has an explicit required condition (`Sample20`) |

`pipeline/0_baselines/check_inputs.py` re-reads every entry from its workbook cell and stops
if anything differs.

## `repairs.json`

This file holds two documented repaired copies. Each keeps the original's fields and adds
`id_suffix` (`R1`) and `repair`, which describes exactly what was changed and why:

- **S095-GRK-R1** replaces S095-GRK, which PlantUML rejects because of an orphan
  `repeat while`. The repaired copy is the baseline for S095-GRK in every round.
- **S118-DSK-R1** is a fork/join diagram that used `backward:` outside a repeat loop.
