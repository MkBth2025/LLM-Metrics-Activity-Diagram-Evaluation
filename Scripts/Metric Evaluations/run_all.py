#!/usr/bin/env python3
"""Run all metric analyses of the paper in the right order, offline.

Steps (each writes its own folder under --output):

    dmc_results       dmc_analysis.py            DMC, Sec. 4.1.1, Table 6
    dmc_v1_results    dmc_analysis_v1_counts.py  construct counts for Table 4
    ged_results       ged_analysis.py            GED, Sec. 4.1.2, Table 7   (slow)
    tjs_results       tjs_analysis.py            TJS, Sec. 4.1.3, Table 8
    rac_results       rac_analysis.py            RAC, Sec. 4.2.1, Table 9
    ccov_results      ccov_analysis.py           CCov, Sec. 4.2.2, Table 10
    frbr_results      frbr_analysis.py           FR/BR, Sec. 4.3.1, Table 11
    wfn_results       wfn_analysis.py            soundness, Sec. 4.3.2, Table 12
    descriptives      descriptives.py            Tables 4 and 5
    crossmetric       crossmetric_analysis.py    Sec. 4.4, Tables 13 and 14

All options are the ones recorded in the published run_metadata.json files.
Nothing is downloaded: the spaCy model and WordNet must be installed once
beforehand (see README.md); the script checks this before it starts.

Usage:
    python run_all.py                      # everything, into ./results
    python run_all.py --only dmc frbr      # selected steps
    python run_all.py --compare            # afterwards, compare with the published CSVs
"""

import argparse
import importlib
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
DEFAULT_DATA = REPO / "Results" / "Datasets"

# Model name -> workbook in Results/Datasets (the files used for the published results).
WORKBOOKS = {
    "GPT": "UserStories_Chatgpt.xlsx",
    "Claude": "UserStories_Claude.xlsx",
    "DeepSeek": "UserStories_DeepSeek.xlsx",
    "Gemini": "UserStories_Gemini.xlsx",
    "Grok": "UserStories_Grok.xlsx",
}

# Versions recorded in the published run_metadata.json files.
RECORDED_VERSIONS = {
    "numpy": "2.5.3", "pandas": "3.0.5", "scipy": "1.18.1", "statsmodels": "0.15.0",
    "networkx": "3.7", "spacy": "3.8.18", "nltk": "3.10.4",
}
NLP_STEPS = {"rac", "ccov"}


def steps(out, inputs, ged_jobs, plantuml_jar=None):
    """(name, output folder, script, extra arguments) in run order."""
    dmc_extra = ["--plantuml-jar", str(Path(plantuml_jar).resolve())] if plantuml_jar else []
    return [
        ("dmc", "dmc_results", "dmc_analysis.py", dmc_extra),
        ("dmc_v1", "dmc_v1_results", "dmc_analysis_v1_counts.py", []),
        ("ged", "ged_results", "ged_analysis.py", ["--jobs", str(ged_jobs)]),
        ("tjs", "tjs_results", "tjs_analysis.py", ["--ged-results", str(out / "ged_results" / "pairs.csv")]),
        ("rac", "rac_results", "rac_analysis.py", []),
        ("ccov", "ccov_results", "ccov_analysis.py", []),
        ("frbr", "frbr_results", "frbr_analysis.py", ["--dmc-results", str(out / "dmc_results" / "diagrams.csv")]),
        ("wfn", "wfn_results", "wfn_analysis.py", []),
        ("descriptives", "descriptives", "descriptives.py",
         ["--counts", str(out / "dmc_v1_results" / "diagram_counts.csv")]),
        ("crossmetric", "crossmetric", "crossmetric_analysis.py", None),  # reads the results folder
    ]


DEPENDS_ON = {
    "tjs": ["ged"], "frbr": ["dmc"], "descriptives": ["dmc_v1"],
    "crossmetric": ["dmc", "ged", "tjs", "rac", "ccov", "frbr", "wfn"],
}


def check_environment(selected):
    """Fail early, with instructions, if a package or offline resource is missing."""
    problems, notes = [], []
    if sys.version_info < (3, 12):
        problems.append(f"Python {sys.version.split()[0]} is too old; the pinned packages need Python 3.12 or newer.")
    packages = ["numpy", "pandas", "scipy", "statsmodels", "networkx", "matplotlib", "openpyxl"]
    if NLP_STEPS & selected:
        packages += ["spacy", "nltk"]
    for name in packages:
        try:
            module = importlib.import_module(name)
        except ImportError:
            problems.append(f"Python package '{name}' is not installed (pip install -r requirements.txt).")
            continue
        recorded = RECORDED_VERSIONS.get(name)
        version = getattr(module, "__version__", "?")
        if recorded and version != recorded:
            notes.append(f"{name} {version} is installed; the published results used {recorded}.")

    if NLP_STEPS & selected and not problems:
        import spacy
        try:
            nlp = spacy.load("en_core_web_sm")
            if nlp.meta.get("version") != "3.8.0":
                notes.append(f"en_core_web_sm {nlp.meta.get('version')} is installed; the published results used 3.8.0.")
        except OSError:
            problems.append("spaCy model 'en_core_web_sm' is missing. Install it once with:\n"
                            "      python -m spacy download en_core_web_sm-3.8.0 --direct")
        import nltk
        missing = []
        for resource in ("corpora/wordnet", "corpora/omw-1.4"):
            try:
                nltk.data.find(resource)
            except LookupError:
                try:
                    nltk.data.find(resource + ".zip")
                except LookupError:
                    missing.append(resource.split("/")[1])
        if missing:
            problems.append(f"NLTK data missing: {', '.join(missing)} (searched: {', '.join(nltk.data.path)}). "
                            "Install it once with:\n"
                            "      python -c \"import nltk; nltk.download('wordnet'); nltk.download('omw-1.4')\"\n"
                            "    or point the NLTK_DATA environment variable to a folder that contains it.")
    for note in notes:
        print(f"Note: {note}")
    if problems:
        print("\nThe environment is not ready:")
        for p in dict.fromkeys(problems):
            print(f"  - {p}")
        sys.exit(1)


def run_step(name, script, args, log_path):
    command = [sys.executable, str(HERE / script), *args]
    print(f"[{name}] running {script} (log: {log_path})", flush=True)
    start = time.time()
    with log_path.open("w", encoding="utf-8") as log:
        log.write(" ".join(command) + "\n\n")
        log.flush()
        proc = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, cwd=HERE)
    minutes = (time.time() - start) / 60
    if proc.returncode != 0:
        tail = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-15:]
        print("\n".join("    " + line for line in tail))
        sys.exit(f"[{name}] failed after {minutes:.1f} min (exit code {proc.returncode}); see {log_path}")
    print(f"[{name}] done in {minutes:.1f} min", flush=True)


def main():
    names = [s[0] for s in steps(Path("."), [], 1)]
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA,
                        help=f"folder with the five UserStories_*.xlsx workbooks (default: {DEFAULT_DATA})")
    parser.add_argument("--output", type=Path, default=Path("results"), help="output folder (default: results)")
    parser.add_argument("--only", nargs="+", choices=names, metavar="STEP",
                        help=f"run only these steps: {', '.join(names)}")
    parser.add_argument("--ged-jobs", type=int, default=2,
                        help="parallel processes for GED (default 2, as in the published run)")
    parser.add_argument("--plantuml-jar", type=Path,
                        help="optional local plantuml.jar: DMC then also syntax-checks every diagram with "
                             "PlantUML (needs Java; not used for the published run_metadata)")
    parser.add_argument("--compare", action="store_true",
                        help="compare the results with the published CSVs when finished")
    args = parser.parse_args()

    selected = set(args.only or names)
    check_environment(selected)

    missing = [f for f in WORKBOOKS.values() if not (args.data / f).is_file()]
    if missing:
        sys.exit(f"Workbooks not found in {args.data}: {', '.join(missing)}")
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    (out / "logs").mkdir(exist_ok=True)
    inputs = [x for model, f in WORKBOOKS.items() for x in ("--input", f"{model}={(args.data / f).resolve()}")]

    if args.plantuml_jar and not args.plantuml_jar.is_file():
        sys.exit(f"PlantUML jar not found: {args.plantuml_jar}")
    plan = steps(out, inputs, args.ged_jobs, args.plantuml_jar)
    folders = {name: folder for name, folder, _, _ in plan}
    for name in selected:  # fail before running anything
        for dependency in DEPENDS_ON.get(name, []):
            if dependency not in selected and not (out / folders[dependency]).is_dir():
                sys.exit(f"Step '{name}' needs the results of '{dependency}' in {out}; "
                         f"add '{dependency}' to --only or run it first.")
    for name, folder, script, extra in plan:
        if name not in selected:
            continue
        if extra is None:  # crossmetric reads all result folders
            step_args = ["--results", str(out), "--output", str(out / folder)]
        else:
            step_args = [*inputs, "--output", str(out / folder), *extra]
        run_step(name, script, step_args, out / "logs" / f"{name}.log")

    print(f"\nAll selected steps finished. Results: {out}")
    if args.compare:
        print()
        result = subprocess.run([sys.executable, str(HERE / "compare_results.py"), str(out)])
        sys.exit(result.returncode)


if __name__ == "__main__":
    main()
