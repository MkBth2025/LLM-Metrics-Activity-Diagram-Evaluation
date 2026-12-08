"""Paths and offline resources shared by every pipeline script.

Everything is resolved relative to the repository root, so the scripts run from
any working directory and never touch the network:

* the spaCy model en_core_web_sm 3.8.0 is loaded from vendor/python/
* NLTK WordNet is loaded from vendor/nltk_data/
* PlantUML 1.2024.7 is vendor/plantuml/plantuml.jar (needs a Java runtime)

Environment variables (all optional):
  SEEDED_RESULTS   output folder (default: <repo>/results)
  PLANTUML_JAR     another PlantUML jar
  SEEDED_NO_RENDER set to 1 to skip PlantUML rendering checks (no Java needed);
                   render checks are then reported as "not checked"
"""
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "lib"
METRICS = ROOT / "metrics"
DATA = ROOT / "data"
WORKBOOKS = DATA / "workbooks"
VENDOR = ROOT / "vendor"
RESULTS = Path(os.environ.get("SEEDED_RESULTS", ROOT / "results")).resolve()
JAR = Path(os.environ.get("PLANTUML_JAR", VENDOR / "plantuml" / "plantuml.jar"))

DIAGRAMS = DATA / "diagrams.json"   # the 125 source diagrams (file, row, column, code)
REPAIRS = DATA / "repairs.json"     # the two documented repaired copies

# ---------------------------------------------------------------- import paths and offline resources
for p in (METRICS, LIB, VENDOR / "python"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
_nltk_dir = str(VENDOR / "nltk_data")
os.environ["NLTK_DATA"] = _nltk_dir + (os.pathsep + os.environ["NLTK_DATA"] if os.environ.get("NLTK_DATA") else "")
if "nltk" in sys.modules:
    import nltk
    if _nltk_dir not in nltk.data.path:
        nltk.data.path.insert(0, _nltk_dir)
os.environ.setdefault("HF_HUB_OFFLINE", "1")


def metric(name):
    """Path of a metric script in metrics/ (e.g. metric('ged_analysis'))."""
    return str(METRICS / f"{name}.py")


def load_metric(name, alias=None):
    """Import a metric script from metrics/ by file path (the scripts are used unmodified)."""
    alias = alias or name
    if alias in sys.modules:
        return sys.modules[alias]
    spec = importlib.util.spec_from_file_location(alias, metric(name))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    spec.loader.exec_module(mod)
    return mod


def out(*parts, mkdir=True):
    """A path under the results folder; parent folders are created."""
    p = RESULTS.joinpath(*parts)
    if mkdir:
        (p if p.suffix == "" else p.parent).mkdir(parents=True, exist_ok=True)
    return p


def load_json(path):
    import json
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_json(obj, path, **kw):
    import json
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, **kw)


def diagrams():
    return load_json(DIAGRAMS), load_json(REPAIRS)


# ---------------------------------------------------------------- PlantUML rendering check
def render_enabled():
    if os.environ.get("SEEDED_NO_RENDER") == "1":
        return False
    return shutil.which("java") is not None and JAR.exists()


_warned = False


def render(puml_path):
    """Render one .puml file to PNG next to it.

    Returns True (rendered without error), False (PlantUML reported an error or wrote
    no image) or None (rendering disabled or no Java runtime: not checked).
    """
    global _warned
    if not render_enabled():
        if not _warned:
            print("[config] PlantUML rendering not checked (SEEDED_NO_RENDER=1 or no Java runtime)", file=sys.stderr)
            _warned = True
        return None
    puml_path = Path(puml_path)
    rr = subprocess.run(["java", "-Djava.awt.headless=true", "-jar", str(JAR), "-tpng", str(puml_path)],
                        capture_output=True, text=True)
    return puml_path.with_suffix(".png").exists() and "Error" not in (rr.stdout + rr.stderr)


def yn(v, yes="Yes", no="NO"):
    """Display a check value: Yes / NO / 'not checked' (None)."""
    return "not checked" if v is None else (yes if v else no)
