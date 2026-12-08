"""Run the built-in --self-test of every metric script in metrics/, offline.

The scripts are called through their own command-line interfaces, unmodified. Scripts that
load other modules get them from metrics/ (GED-2.0 parser, RAC-2.0, frbr_shared.py).
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import os
import subprocess

M = config.metric
env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(config.VENDOR / "python"), str(config.METRICS)]),
           NLTK_DATA=str(config.VENDOR / "nltk_data"))
TESTS = {
    "DMC-3.0": [M("dmc_analysis"), "--self-test"],
    "GED-2.0": [M("ged_analysis"), "--self-test"],
    "TJS-2.0": [M("tjs_analysis"), "--self-test", "--ged-module", M("ged_analysis")],
    "RAC-2.0": [M("rac_analysis"), "--self-test", "--ged-module", M("ged_analysis")],
    "CCOV-2.0": [M("ccov_analysis"), "--self-test", "--rac-module", M("rac_analysis"), "--ged-module", M("ged_analysis")],
    "FRBR-2.0": [M("frbr_analysis"), "--self-test", "--ged-module", M("ged_analysis")],
    "WFN-2.0": [M("wfn_analysis"), "--self-test", "--frbr-module", M("frbr_shared"), "--ged-module", M("ged_analysis")],
}
failed = []
for name, cmd in TESTS.items():
    r = subprocess.run([sys.executable] + cmd, capture_output=True, text=True, env=env, cwd=config.METRICS)
    tail = (r.stdout + r.stderr).strip().splitlines()[-1:] or [""]
    print(f"{name:9s} {'passed' if r.returncode == 0 else 'FAILED'}  {tail[0][:100]}")
    if r.returncode:
        failed.append(name)
        print(r.stdout[-2000:], r.stderr[-2000:])
sys.exit(1 if failed else 0)
