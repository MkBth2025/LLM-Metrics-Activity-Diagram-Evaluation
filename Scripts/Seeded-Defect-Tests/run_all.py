#!/usr/bin/env python3
"""Run the whole seeded-defect-test pipeline offline, in order.

    python run_all.py                    # everything (baselines + rounds 1-7)
    python run_all.py --rounds 2 5       # baselines + the listed rounds only
    python run_all.py --no-render        # skip PlantUML rendering checks (no Java needed)
    python run_all.py --check            # afterwards, compare results/ with reference_results/

Every step reads and writes under results/ (or $SEEDED_RESULTS). Steps run as separate
processes so that each one starts from a clean interpreter, exactly as when run by hand.
"""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
P = ROOT / "pipeline"
STEPS = {
    0: ["0_baselines/check_inputs.py", "0_baselines/build.py", "0_baselines/write.py"],
    1: ["1_dmc/mutate.py", "1_dmc/evaluate.py", "1_dmc/report.py"],
    2: ["2_ged/mutate.py", "2_ged/evaluate.py", "2_ged/chain_shift_rule.py", "2_ged/report.py"],
    3: ["3_tjs/mutate.py", "3_tjs/evaluate.py", "3_tjs/report.py"],
    4: ["4_rac/mutate.py", "4_rac/evaluate.py", "4_rac/report.py"],
    5: ["5_ccov/mutate.py", "5_ccov/evaluate.py", "5_ccov/report.py"],
    6: ["6_frbr/mutate.py", "6_frbr/evaluate.py", "6_frbr/report.py"],
    7: ["7_wfn/mutate.py", "7_wfn/evaluate.py", "7_wfn/report.py"],
}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rounds", type=int, nargs="*", default=list(range(1, 8)), help="rounds to run (default: 1-7)")
    ap.add_argument("--no-render", action="store_true", help="skip PlantUML rendering checks (no Java runtime needed)")
    ap.add_argument("--skip-baselines", action="store_true", help="reuse results/0_baselines from an earlier run")
    ap.add_argument("--self-tests", action="store_true", help="first run the --self-test of every metric script")
    ap.add_argument("--check", action="store_true", help="compare results/ with reference_results/ at the end")
    a = ap.parse_args()
    env = dict(os.environ, PYTHONHASHSEED="0", PYTHONDONTWRITEBYTECODE="1")
    if a.no_render:
        env["SEEDED_NO_RENDER"] = "1"
    todo = ([] if a.skip_baselines else STEPS[0]) + [s for r in sorted(a.rounds) for s in STEPS[r]]
    if a.self_tests:
        todo = ["../tools/self_tests.py"] + todo
    if a.check:
        todo.append("../tools/compare_results.py")
    t0 = time.time()
    for s in todo:
        print(f"\n=== {s}", flush=True)
        t = time.time()
        r = subprocess.run([sys.executable, str((P / s).resolve())], cwd=ROOT, env=env)
        if r.returncode:
            sys.exit(f"step failed: {s} (exit {r.returncode})")
        print(f"--- {s}: {time.time() - t:.0f} s", flush=True)
    print(f"\nAll steps finished in {(time.time() - t0) / 60:.1f} min. Results: {env.get('SEEDED_RESULTS', ROOT / 'results')}")


if __name__ == "__main__":
    main()
