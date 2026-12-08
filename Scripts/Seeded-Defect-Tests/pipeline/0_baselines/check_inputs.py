"""Step 0a: check the inputs and the offline resources before anything else runs.

* every diagram in data/diagrams.json is taken verbatim from its workbook in
  data/workbooks/ (sheet 'Reordered', the recorded row, column 'T 0.0'), with the same story;
* the two repaired copies in data/repairs.json point to existing originals;
* the vendored spaCy model and WordNet load without network access;
* Java and the vendored PlantUML jar are available (otherwise rendering checks are skipped).
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import config  # repository paths, offline resources, metrics/ and lib/ on sys.path
import hashlib
from collections import Counter

import openpyxl

D, REP = config.diagrams()
books, bad = {}, []
for d in D:
    if d["file"] not in books:
        ws = openpyxl.load_workbook(config.WORKBOOKS / d["file"], read_only=True)["Reordered"]
        rows = list(ws.iter_rows(values_only=True))
        books[d["file"]] = (rows[0], rows)
    hdr, rows = books[d["file"]]
    rec = dict(zip(hdr, rows[d["row"] - 1]))
    if rec["T 0.0"] != d["code"] or rec["User Story"] != d["story"]:
        bad.append((d["set"], d["num"], d["model"], d["row"]))
if bad:
    sys.exit(f"diagrams.json does not match the workbooks for {len(bad)} diagrams: {bad[:5]}")
keys = {(d["set"], d["num"], d["model"]) for d in D}
for r in REP:
    assert (r["set"], r["num"], r["model"]) in keys, r
print(f"diagrams.json: {len(D)} diagrams, all verbatim from the workbooks ({dict(Counter(d['set'] for d in D))})")
names = ", ".join("S%03d %s" % (r["num"], r["model"]) for r in REP)
print(f"repairs.json: {len(REP)} documented repaired copies ({names})")
for f in sorted(config.WORKBOOKS.glob("*.xlsx")):
    print(f"  {f.name}: sha256 {hashlib.sha256(f.read_bytes()).hexdigest()[:16]}…")

# ---------------------------------------------------------------- offline resources
import spacy
nlp = spacy.load("en_core_web_sm")
print(f"spaCy {spacy.__version__}, model {nlp.meta['name']} {nlp.meta['version']} (from {pathlib.Path(nlp.path).parent})")
import nltk
from nltk.corpus import wordnet
wordnet.ensure_loaded()
print(f"NLTK {nltk.__version__}, WordNet {wordnet.get_version()} (from {config.VENDOR / 'nltk_data'})")
if config.render_enabled():
    import subprocess
    v = subprocess.run(["java", "-jar", str(config.JAR), "-version"], capture_output=True, text=True).stdout.splitlines()
    print(f"{v[0] if v else 'PlantUML'} ({config.JAR})")
else:
    print("PlantUML rendering checks disabled (SEEDED_NO_RENDER=1 or no Java runtime): they will be reported as 'not checked'")
