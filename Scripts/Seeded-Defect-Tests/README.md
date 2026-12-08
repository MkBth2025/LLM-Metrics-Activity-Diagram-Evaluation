# Seeded defect tests for LLM-generated UML activity diagrams

Code and data for the seeded defect tests in *Evaluating Large Language Models for UML
Activity Diagram Generation: An Empirical Study of Reproducibility, Coverage, and Workflow
Properties*.

The tests check whether each evaluation metric responds as expected to controlled changes.
Each metric script is run unmodified on 100 baseline diagrams and on seeded modifications of
them, and the observed responses are compared with responses recorded before the metric was
run. The baselines are 20 user stories × 5 LLMs, the first generation at temperature 0.0.
There are seven rounds, one per metric:

| Round | Metric (script) | Seeded changes | Seed |
|---|---|---|---|
| 1 | Decision–merge consistency (`dmc_analysis.py`, DMC-3.0) | add/remove a decision–merge, add a fork–join, rewire with counts kept, reword | fixed in `lib/mut1.py` |
| 2 | Graph edit distance (`ged_analysis.py`, GED-2.0) | identical copy, action/decision relabel, insert, remove, redirect an edge, rename node IDs | 707107 |
| 3 | Trace Jaccard similarity (`tjs_analysis.py`, TJS-2.0) | insert into a sequence, new-sequence branch, remove a unique branch, labels only, duplicate-sequence branch | 31415 |
| 4 | Required-action coverage (`rac_analysis.py`, RAC-2.0) | replace, restore, equivalent wording, unrelated action, duplicate, verb kept / object replaced | 271828 |
| 5 | Condition coverage (`ccov_analysis.py`, CCOV-2.0) | replace, restore, equivalent wording, unrelated decision, duplicate, reversed negation, changed threshold/Boolean | 161803 |
| 6 | Forward/backward reachability (`frbr_analysis.py`, FRBR-2.0) | unreachable action, reconnect, closed loop without exit, restore exit, isolated action, labels/display only | 141421 |
| 7 | Workflow soundness (`wfn_analysis.py`, WFN-2.0) | reachable deadlock, token left behind, never-enabled transition, repair, sequential insertion, labels only | 173205 |

## Quick start

```bash
python -m pip install -r requirements.txt   # once; the only step that needs a network or a local wheelhouse
python run_all.py --check                   # whole pipeline, then compare with reference_results/
```

`run_all.py` takes 11–13 minutes on one CPU. Most of that time goes on starting Java
for each PlantUML rendering check. With `--no-render` it takes under 2 minutes and needs no Java. The output then differs from
`reference_results/` only in the rendering-check cells, which read `not checked`.

Other options:

```bash
python run_all.py --rounds 4 5        # baselines + rounds 4 and 5 only
python run_all.py --self-tests        # first run every metric script's --self-test
python tools/compare_results.py       # compare an existing results/ with reference_results/
python tools/render_baselines.py      # optional: PNGs of the 100 baselines (results/renders/)
```

Each script can also be run on its own from any directory, e.g. `python pipeline/4_rac/evaluate.py`.
It reads its inputs from `results/` (written by the earlier steps) and writes its outputs there.

## Offline by design

Nothing is downloaded at run time:

- The spaCy model `en_core_web_sm` 3.8.0, NLTK WordNet 3.0 and PlantUML 1.2024.7 are in
  `vendor/` (see `vendor/README.md` for versions and licenses). `lib/config.py` points the code
  at them, so there is no `spacy download` or `nltk.download()`.
- All paths are relative to the repository. Set `SEEDED_RESULTS` to write elsewhere.
- The mutations use fixed seeds, and `run_all.py` fixes `PYTHONHASHSEED`, so every run produces
  the same workbooks.

Still required on the machine:

- **Python 3.12 or newer**, with the packages in `requirements.txt`. The pinned versions are
  the ones that produced the reference results. NumPy 2.5 needs Python 3.12 or newer.
- **A Java runtime**, for the PlantUML rendering checks only. Without Java, or with
  `--no-render`, these checks are reported as `not checked`. All metric results are unaffected.

To install on a machine with no internet access, build a wheelhouse on a connected machine
with the **same OS and Python version**, copy it over, and install from it:

```bash
python -m pip download -r requirements.txt -d wheelhouse                    # connected machine
python -m pip install --no-index --find-links wheelhouse -r requirements.txt  # offline machine
```

## Repository layout

```
data/
  workbooks/            the five generated-diagram workbooks (150 stories × 3 temperatures × 2 runs; sheet "Reordered")
  diagrams.json         the sampled diagrams, copied verbatim from the workbooks (file, row, story, PlantUML):
                        100 for the 20-story sample (Sample20) + 25 for the 5 fork/join stories (ForkJoin5)
  repairs.json          two documented repaired copies (S095-GRK-R1 replaces an original PlantUML rejects)
metrics/                the seven metric scripts, unmodified, plus frbr_shared.py (see below)
lib/
  config.py             repository paths, vendored resources, optional PlantUML rendering
  core.py               PlantUML parser → control-flow graph → reachability → Petri net (baseline pipeline)
  reqs.py               required actions and conditions per story (manually derived from each story's meaning)
  coverage.py           manually reviewed coverage: which exact diagram label covers each requirement
  gcompare.py           ID-independent graph comparison used to state expected GED values
  mut1.py … mut5.py     mutation operators and expected-response rules shared by the rounds
pipeline/
  0_baselines/          check_inputs.py → build.py → write.py           ⇒ Diagram_Baselines.xlsx
  1_dmc/ … 7_wfn/       mutate.py → evaluate.py → report.py per round   ⇒ Mutants_*.xlsx and *_Baseline_vs_Mutants_*.xlsx
                        (round 2 also has chain_shift_rule.py between evaluate and report)
tools/                  self_tests.py, compare_results.py, render_baselines.py
reference_results/      the 15 workbooks reported in the paper, for comparison
vendor/                 PlantUML jar, spaCy model, WordNet (unmodified third-party resources)
run_all.py              runs everything in order
```

## What each step produces (under `results/`)

| Step | Output |
|---|---|
| `0_baselines` | `Diagram_Baselines.xlsx`: requirement inventory, coverage with exact labels, control nodes, node/edge lists with stable IDs, reachability, Petri-net soundness, node-type paths of the fork/join set |
| `N_*/mutate.py` | `Mutants_*.xlsx`: every modified diagram with its PlantUML code, the change, its location, and the intended expected response. Also checks that each edit was realised as specified and that the diagram still renders. |
| `N_*/evaluate.py` | `*_results.json`: the metric script's output for baselines, modified diagrams and intermediate versions |
| `N_*/report.py` | `*_Baseline_vs_Mutants_*.xlsx`: observed vs expected per diagram, with a summary per change type and a README sheet |

Expected end state (`Summary` sheets):

| Round | Diagrams | Met the implementation-level expectation |
|---|---|---|
| 1 DMC | 100 | 100 |
| 2 GED | 100 (115 pairs) | 115 pairs |
| 3 TJS | 100 | 100 (stated response occurred: 97) |
| 4 RAC | 100 | 97 (agrees with the intended expectation: 60) |
| 5 CCov | 100 (CCov defined for 40) | 95 (agrees with the intended expectation: 23 of the 40) |
| 6 FR/BR | 100 | 100 |
| 7 Soundness | 100 | 100 |

The comparison workbooks separate two kinds of expectation:

- **Intended:** the response the change should cause in principle, recorded when the change
  was made.
- **Implementation-level:** what the metric script, as written, should return.

Where the two differ, the gap is a finding about the metric, not a failure of the test.

## Notes

- **Metric scripts are unmodified.** The pipeline imports them by file path and calls their
  functions. Their command-line statistics need two runs per story at three temperatures, so
  they are not used here.
- **`metrics/frbr_shared.py`** is the FR/BR module that `wfn_analysis.py` loads in round 7. It
  provides `load_ged_module`, `reachability(g, open_flows)` and `repairs_in`. It was written to
  the specification in WFN-2.0's docstring, and WFN-2.0's self-test passes with it. Round 6
  evaluates `frbr_analysis.py` (FRBR-2.0) itself.
- **Fixed sample.** The 20 + 5 stories were sampled once. The sample is recorded in
  `data/diagrams.json`, and `pipeline/0_baselines/check_inputs.py` verifies that every entry
  matches its workbook cell.
- **Manual annotations.** `lib/reqs.py` and `lib/coverage.py` hold manual judgments: the
  requirements derived from each story, and which label covers each one. They are inputs, not
  computed.
- **Repaired copy.** S095-GRK is rejected by PlantUML (an orphan `repeat while`), so its
  repaired copy S095-GRK-R1 is the baseline in every round. The repair is documented in
  `data/repairs.json`.
