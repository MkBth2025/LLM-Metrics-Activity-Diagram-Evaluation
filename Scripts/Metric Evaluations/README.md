# Metric evaluations

These scripts compute every automated metric reported in the paper from the 4,500 generated diagrams, together with the statistics, tables and figures. They reproduce the contents of `Results/Metric Evaluations Results/`.

Everything runs offline once the dependencies are installed. No script calls a web service or an LLM, and nothing is downloaded while the analyses run.

## Contents

| Script | Metric | Paper | Output folder |
|---|---|---|---|
| `dmc_analysis.py` | Decision–Merge Consistency | Sec. 4.1.1, Table 6 | `dmc_results` |
| `dmc_analysis_v1_counts.py` | Source-level decision/merge/fork/join counts | Table 4 | `dmc_v1_results` |
| `ged_analysis.py` | Graph Edit Distance; also the shared PlantUML parser used by all graph-based metrics | Sec. 4.1.2, Table 7 | `ged_results` |
| `tjs_analysis.py` | Trace Jaccard Similarity | Sec. 4.1.3, Table 8 | `tjs_results` |
| `rac_analysis.py` | Requirement Action Coverage | Sec. 4.2.1, Table 9 | `rac_results` |
| `ccov_analysis.py` | Condition Coverage | Sec. 4.2.2, Table 10 | `ccov_results` |
| `frbr_analysis.py` | Forward and backward reachability | Sec. 4.3.1, Table 11 | `frbr_results` |
| `wfn_analysis.py` | Workflow soundness (Petri nets) | Sec. 4.3.2, Table 12 | `wfn_results` |
| `descriptives.py` | Diagram elements and size | Tables 4 and 5 | `descriptives` |
| `crossmetric_analysis.py` | Correlations and temperature effects across metrics | Sec. 4.4, Tables 13 and 14 | `crossmetric` |
| `run_all.py` | Runs all of the above in the right order with the published options | | |
| `compare_results.py` | Compares regenerated CSVs with the published ones | | |

The ten analysis scripts are byte-identical to the ones that produced the published results. Each results folder contains a `run_metadata.json` with the script's SHA-256 hash, the SHA-256 hashes of the input workbooks, all options and the package versions. You can check a script against it:

```bash
python -c "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" ged_analysis.py
```

Each script also writes a `report.md` and a `methodology.md` (definitions) into its output folder.

## Requirements

- Python 3.12 or newer (the published results used Python 3.13; the pinned numpy, scipy and networkx versions need 3.12)
- The packages in `requirements.txt`, pinned to the versions used for the published results
- For RAC and CCov only: the spaCy English model `en_core_web_sm` 3.8.0 and the NLTK WordNet 3.0 data
- Optional: Java and a local `plantuml.jar`, only if DMC should also syntax-check each diagram with PlantUML (see `--plantuml-jar` below)

No GPU is needed. About 1 GB of RAM is enough.

## One-time setup (needs internet)

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m spacy download en_core_web_sm-3.8.0 --direct
python -c "import nltk; nltk.download('wordnet'); nltk.download('omw-1.4')"
```

NLTK stores the data in a per-user folder (usually `~/nltk_data`). To keep it elsewhere, set the `NLTK_DATA` environment variable before downloading and before running the analyses.

If NLTK refuses to download behind a proxy, set `NLTK_ALLOW_PROXIED_URLOPEN=1` for the download command.

### Installing on a machine without internet

On a machine with internet access, with the same operating system and Python version:

```bash
pip download -r requirements.txt -d wheels
pip download https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl -d wheels
python -c "import nltk; nltk.download('wordnet', download_dir='nltk_data'); nltk.download('omw-1.4', download_dir='nltk_data')"
```

Copy `wheels/` and `nltk_data/` to the offline machine, then:

```bash
pip install --no-index --find-links wheels -r requirements.txt en_core_web_sm
export NLTK_DATA=/path/to/nltk_data      # Windows: set NLTK_DATA=C:\path\to\nltk_data
```

## Running everything

From this folder:

```bash
python run_all.py --compare
```

This reads the five workbooks in `Results/Datasets/`, runs all steps and writes the results to `./results/`, with one log per step in `results/logs/`. `--compare` then checks every CSV against `Results/Metric Evaluations Results/`.

Before it starts, `run_all.py` checks that all packages, the spaCy model and WordNet are installed. It also says if a package version differs from the published run.

| Option | Meaning |
|---|---|
| `--output DIR` | Output folder (default `results`). |
| `--data DIR` | Folder with the five `UserStories_*.xlsx` workbooks (default `Results/Datasets`). |
| `--only STEP ...` | Run only some steps: `dmc dmc_v1 ged tjs rac ccov frbr wfn descriptives crossmetric`. Steps that need another step's results (TJS needs GED, FR/BR needs DMC, descriptives needs DMC v1, crossmetric needs all metrics) look for them in the output folder. |
| `--ged-jobs N` | Parallel processes for GED (default 2, as in the published run). |
| `--plantuml-jar PATH` | Also syntax-check every diagram with a local PlantUML (needs Java). The published run did not use this. |
| `--compare` | Compare the results with the published CSVs when finished. |

### Run time

These times were measured on a machine with two CPU cores:

| Step | Time |
|---|---|
| DMC, DMC v1, FR/BR, soundness, RAC, CCov, descriptives, crossmetric | under 15 seconds each |
| TJS | about 1 minute |
| GED | about 50 minutes (most of it on Claude's large diagrams) |

GED stores every scored pair in `ged_results/cache_pairs_*.jsonl`. If a run is interrupted, running it again with the same options continues where it stopped.

## Running a single script

Every script can also be run on its own. All of them take the workbooks as repeated `--input MODEL=WORKBOOK` arguments, for example:

```bash
python ged_analysis.py \
    --input GPT=../../Results/Datasets/UserStories_Chatgpt.xlsx \
    --input Claude=../../Results/Datasets/UserStories_Claude.xlsx \
    --input DeepSeek=../../Results/Datasets/UserStories_DeepSeek.xlsx \
    --input Gemini=../../Results/Datasets/UserStories_Gemini.xlsx \
    --input Grok=../../Results/Datasets/UserStories_Grok.xlsx \
    --output results/ged_results --jobs 2
```

The docstring of `dmc_analysis_v1_counts.py` still calls it by an earlier name, `dmc_analysis_revised.py`; it is the same script.

`python <script> --help` lists all options, and `python <script> --self-test` runs the script's built-in tests in a few seconds.

When running scripts by hand, always give `--output`. `dmc_analysis.py` and `dmc_analysis_v1_counts.py` both default to `dmc_results`, so the second would overwrite the first. `run_all.py` avoids this.

## Input format

Each workbook holds the diagrams of one LLM: 300 rows (150 user stories × 2 generations) and the columns `User Story`, `T 0.0`, `T 0.5` and `T 1.0`, each holding PlantUML code. The two generations of a story are consecutive rows. Stories are identified by the first 16 hex digits of the SHA-256 hash of their text (`story_id` in all outputs), so results from different scripts and models can be joined.

The published results were computed from `Results/Datasets/UserStories_*.xlsx`. `Results/Generated Diagrams/Diagrams per LLM/*.xlsx` contain the same diagrams in files with different hashes.

## Reproducibility notes

These scripts were re-run with the pinned versions and the published options, and every CSV was compared with `Results/Metric Evaluations Results/` using `compare_results.py`.

- **Identical results.** DMC, DMC v1, TJS, RAC, CCov, FR/BR, soundness and descriptives (Tables 4–6 and 8–12) reproduce the published CSVs exactly. The one exception is TJS's `convergent_validity.csv`, which correlates TJS with GED (see below). Random steps (bootstrap, baseline sampling, annotation samples) use the fixed seed 2026.
- **GED can differ slightly between machines.** GED is computed with an exact solver under a time limit per pair (10 s for same-story pairs, 3 s for the chance baseline). Pairs proven optimal (the `certified_*` columns) come out the same everywhere. For the other pairs, the distance is the best one found within the time limit, which depends on machine speed and load. In the re-run, 6 of 2,250 same-story structural distances (3 label-sensitive) and about 40 of 1,500 baseline distances differed from the published ones. As a result:
  - chance-corrected GED means in Table 7 can differ by up to about 0.007;
  - Table 13 correlations differ by at most 0.002, and no decision in Table 14 changes;
  - one pairwise test is borderline: for Claude, chance-corrected structural GED at T = 0.5 vs T = 1.0 gave p_Holm = .035 in the re-run against .055 published. The paper does not report this comparison as significant.

  All other significance decisions are unchanged. `compare_results.py` therefore reports the files of `ged_results`, TJS's `convergent_validity.csv` and `crossmetric` as differing; check the size of those differences in its output.
- **Row order.** GED scores pairs in parallel, so rows in `ged_results/*.csv` may come out in a different order. `compare_results.py` matches rows by model, story and temperature, so this doesn't count as a difference.
- **Validation sheets.** RAC and CCov write annotation sheets for manual review (`inventory_review_sheet.csv`, `match_annotation_sheet.csv`, `annotation_sheet.csv`). Filled-in sheets can be passed back with `--inventory-review`, `--match-annotations` and `--annotations`. The published results were computed without them, as the `report.md` files state.
