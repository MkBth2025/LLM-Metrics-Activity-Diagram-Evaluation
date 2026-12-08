"""Optional: render the baseline diagrams (data/diagrams.json + data/repairs.json) to PNG.

Writes results/renders/<ID>.puml and <ID>.png using the vendored PlantUML jar (Java needed).
IDs follow the paper: S<story>-<model> (GPT, CLA, DSK, GEM, GRK), repaired copies end in -R1,
and the fork/join set is prefixed with F.

    python tools/render_baselines.py [--set Sample20|ForkJoin5|all]
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "lib"))
import config  # repository paths, offline resources
import argparse
import re

ap = argparse.ArgumentParser()
ap.add_argument("--set", default="Sample20", choices=["Sample20", "ForkJoin5", "all"])
a = ap.parse_args()
if not config.render_enabled():
    sys.exit("Rendering needs a Java runtime (and SEEDED_NO_RENDER unset).")
AB = {"ChatGPT": "GPT", "Claude": "CLA", "DeepSeek": "DSK", "Gemini": "GEM", "Grok": "GRK"}
D, REP = config.diagrams()
out = config.out("renders")
n = ok = 0
for d in D + REP:
    if a.set != "all" and d["set"] != a.set:
        continue
    did = ("F" if d["set"] == "ForkJoin5" else "") + f"S{d['num']:03d}-{AB[d['model']]}" + ("-R1" if d.get("id_suffix") else "")
    if d["set"] == "ForkJoin5" and "replacement" in d.get("gen", ""):
        did += "-2nd"
    code = re.sub(r"^```\w*\s*|```\s*$", "", d["code"].strip())       # some generations are wrapped in a code fence
    p = out / f"{did}.puml"
    p.write_text(code, encoding="utf-8")
    r = config.render(p)
    n += 1; ok += bool(r)
    if not r:
        print(f"{did}: PlantUML reported an error (see the original diagram; repaired copies are in data/repairs.json)")
print(f"rendered {ok}/{n} diagrams to {out}")
