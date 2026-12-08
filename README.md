# Evaluating LLM-generated UML activity diagrams

Replication package for *Evaluating Large Language Models for UML Activity Diagram Generation: An Empirical Study of Reproducibility, Coverage, and Workflow Properties*, by Mohammad Kiani Sheikhabadi and Nasir Mehmood Minhas.

The study asks how consistently five language models translate the same user story into a PlantUML activity diagram, how well the diagrams cover the stated requirements, and which workflow defects automated checks can detect. The repository contains the original model outputs, the evaluation code, and the results of seven rounds of controlled diagram modifications. All analyses start from the saved outputs and can run without model API credentials.

## Explore the data

| To inspect | Start here |
|---|---|
| User stories and original PlantUML outputs | [Five input workbooks](Results/Datasets/) |
| Diagrams alongside their user stories | [Diagram galleries by model](Results/Generated%20Diagrams/Diagram%20Visualizations/). After downloading the repository, open the desired model’s `index.html` in a browser. |
| A single generation on GitHub | [PlantUML source](Results/Generated%20Diagrams/Diagram%20Visualizations/GPT/images/s001_r1_T0.0.puml) and [rendered diagram](Results/Generated%20Diagrams/Diagram%20Visualizations/GPT/images/s001_r1_T0.0.png) for GPT, story 1, run 1, temperature 0.0 |
| Metric definitions, scores, and statistical results | [Full-dataset evaluation results](Results/Metric%20Evaluations%20Results/) |
| Expected and observed responses to controlled changes | [Seeded-defect comparison workbooks](Results/Seeded%20Defect%20Testing%20Results/). Each workbook includes a `Summary` sheet. |

The dataset comprises **150 user stories × 5 models × 3 temperatures × 2 generations = 4,500 diagrams**, yielding **2,250 same-condition pairs**. Half the stories came from a public dataset and half were written by the authors. The five models were GPT-5.4, Claude Sonnet 4.6, DeepSeek V4 Pro, Gemini 3.1 Pro (preview), and Grok 4.20 (reasoning).

Each input workbook has a `Reordered` sheet with 300 data rows. Two consecutive rows hold the two runs for a story. The `T 0.0`, `T 0.5`, and `T 1.0` columns hold the PlantUML outputs. In the galleries, filenames use the story number, run, and temperature. The script in [Diagram Generation](Scripts/Diagram%20Generation/README.md) renders these saved outputs and builds the HTML galleries. The original model API collection script is outside this package.

## Find the results behind a paper table

| Paper | Analysis | Saved results |
|---|---|---|
| Tables 4–5 | Diagram elements and node counts | [Descriptive statistics](Results/Metric%20Evaluations%20Results/descriptives/) |
| Table 6 | Decision–Merge Consistency (DMC) within diagrams and skeleton agreement between runs | [DMC report](Results/Metric%20Evaluations%20Results/dmc_results/report.md) |
| Table 7 | Graph Edit Distance (GED), with structural and label-sensitive variants | [GED report](Results/Metric%20Evaluations%20Results/ged_results/report.md) |
| Table 8 | Trace Jaccard Similarity (TJS) for observable action sequences | [TJS report](Results/Metric%20Evaluations%20Results/tjs_results/report.md) |
| Tables 9–10 | Requirement Action Coverage (RAC) and Condition Coverage (CCov) | [RAC report](Results/Metric%20Evaluations%20Results/rac_results/report.md) · [CCov report](Results/Metric%20Evaluations%20Results/ccov_results/report.md) |
| Tables 11–12 | Forward and backward reachability (FR/BR) and workflow soundness under UML-adapted and classical completion semantics | [Reachability report](Results/Metric%20Evaluations%20Results/frbr_results/report.md) · [Soundness report](Results/Metric%20Evaluations%20Results/wfn_results/report.md) |
| Tables 13–14 | Within-model correlations and temperature comparisons | [Cross-metric CSVs and merged pair-level scores](Results/Metric%20Evaluations%20Results/crossmetric/) |
| Table 15 | Seven rounds of seeded-defect tests | [Baseline, modified diagrams, and reference workbooks](Scripts/Seeded-Defect-Tests/reference_results/) |

For example, the [skeleton and graph overlap counts](Results/Metric%20Evaluations%20Results/crossmetric/skeleton_vs_ged_overlap.csv) show that 1,107 pairs had identical decision–merge skeletons. Of those, 329 were also structurally identical under GED. The [pair-level data](Results/Metric%20Evaluations%20Results/crossmetric/merged_pairs.csv) identify the contributing model, story, and temperature for each observation.

For Table 13, the cross-metric script exports the correlation estimates and the range across models. The paper reports the bootstrap confidence intervals separately.

## Run the analyses

Use Python 3.12 or 3.13. The reported analyses used Python 3.13. Each command block below starts at the repository root and assumes an active Python environment. Once the dependencies and language resources are installed, both pipelines run locally.

### Full-dataset metric evaluation

```bash
cd "Scripts/Metric Evaluations"
python -m pip install -r requirements.txt
python -m spacy download en_core_web_sm-3.8.0 --direct
python -m nltk.downloader wordnet omw-1.4
python run_all.py --compare
```

The runner reads the five workbooks in `Results/Datasets/`, writes new outputs to `Scripts/Metric Evaluations/results/`, and compares the regenerated CSVs with the saved results. GED uses a time-limited solver. Distances for pairs whose optimum was not certified can vary with machine speed and load, affecting some downstream statistics. The [metric evaluation guide](Scripts/Metric%20Evaluations/README.md) documents the observed differences, individual steps, and offline setup.

### Seeded-defect tests

```bash
cd "Scripts/Seeded-Defect-Tests"
python -m pip install -r requirements.txt
python run_all.py --check
```

Each of seven rounds applies a controlled change to each of 100 baseline diagrams. Each baseline is the first generation at temperature 0.0 for one of 20 stories and one of five models. Two-step changes also retain intermediate versions. The workbooks distinguish the response expected from the property being measured from the response expected under the metric’s implemented rules. The [sample and repair records](Scripts/Seeded-Defect-Tests/data/README.md) document how each baseline maps back to its workbook cell, including the repair to Grok’s diagram for story 95.

The runner writes to `Scripts/Seeded-Defect-Tests/results/` and compares the workbooks with `reference_results/`. A Java runtime enables rendering checks with the bundled PlantUML JAR. To run only the metric checks without Java, use `python run_all.py --no-render`. The [seeded-defect guide](Scripts/Seeded-Defect-Tests/README.md) lists the change types, manual annotations, and commands for running individual rounds.
