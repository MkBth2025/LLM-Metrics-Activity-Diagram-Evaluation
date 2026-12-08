#!/usr/bin/env python3
"""Render the generated PlantUML activity diagrams and build an offline HTML report.

Input: one or more Excel workbooks with one row per generation, laid out as in
``Results/Generated Diagrams/Diagrams per LLM/<Model>.xlsx``:

    | User Story | T 0.0 | T 0.5 | T 1.0 |
    |------------|-------|-------|-------|
    | As a ...   | code  | code  | code  |   <- first generation (run 1)
    | As a ...   | code  | code  | code  |   <- second generation (run 2)

The first column holds the user story; every further column holds PlantUML code
for one generation condition (here: temperature). Rows with the same story are
consecutive runs. Stories are numbered 1..N in order of first appearance, which
matches the story numbering used in the paper.

For every workbook, the script writes into ``<out>/<workbook name>/``:

    images/sNNN_rR_<column>.puml   PlantUML source, exactly as generated
    images/sNNN_rR_<column>.png    rendered diagram
    images/render_errors.txt       diagrams PlantUML reported errors for
    index.html                     report with all diagrams of every story

and ``<out>/index.html`` linking the per-workbook reports.

Everything runs locally: rendering uses a local plantuml.jar (or a
``plantuml`` command) and the reports load no external resources.
See README.md for setup and usage.
"""

import argparse
import datetime
import html
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from openpyxl import load_workbook

SCRIPT_DIR = Path(__file__).resolve().parent
CHUNK_SIZE = 200  # files per PlantUML call; keeps command lines short on Windows


# --------------------------------------------------------------------- reading


def read_workbook(xlsx_path, sheet=None):
    """Return (condition_columns, stories) where stories is a list of
    (story_text, [(run, column, code), ...]) in order of first appearance."""
    workbook = load_workbook(xlsx_path, read_only=True, data_only=True)
    worksheet = workbook[sheet] if sheet else workbook.worksheets[0]
    rows = worksheet.iter_rows(values_only=True)
    header = next(rows, None)
    if not header or len(header) < 2:
        sys.exit(f"{xlsx_path}: expected a header row with a story column and at least one code column")
    columns = [str(c).strip() if c is not None else f"Column{i + 1}" for i, c in enumerate(header)]
    condition_columns = columns[1:]

    stories = {}  # story text -> list of rows (dict insertion order = first appearance)
    current_story = None
    for row in rows:
        cells = list(row) + [None] * (len(columns) - len(row))
        if all(c is None or (isinstance(c, str) and not c.strip()) for c in cells):
            continue  # empty row
        story = cells[0]
        if isinstance(story, str) and story.strip():
            current_story = " ".join(story.split())
        elif current_story is None:
            sys.exit(f"{xlsx_path}: a row with diagram code appears before any user story")
        # A blank story cell (e.g. a merged cell) continues the previous story.
        stories.setdefault(current_story, []).append(cells[1:])
    workbook.close()

    result = []
    for story, story_rows in stories.items():
        diagrams = []
        for run, cells in enumerate(story_rows, start=1):
            for column, code in zip(condition_columns, cells):
                if isinstance(code, str) and code.strip():
                    diagrams.append((run, column, code.strip()))
        result.append((story, diagrams))
    return condition_columns, result


def diagram_name(story_id, run, column):
    """File stem, e.g. s001_r1_T0.0 for story 1, run 1, column 'T 0.0'."""
    safe_column = re.sub(r"[^A-Za-z0-9._-]", "", column) or "col"
    return f"s{story_id:03d}_r{run}_{safe_column}"


# ------------------------------------------------------------------- rendering


def find_renderer(plantuml_arg):
    """Return the command prefix used to run PlantUML locally."""
    candidates = []
    if plantuml_arg:
        candidates.append(Path(plantuml_arg))
    if os.environ.get("PLANTUML_JAR"):
        candidates.append(Path(os.environ["PLANTUML_JAR"]))
    for folder in (Path.cwd(), SCRIPT_DIR, SCRIPT_DIR / "tools", SCRIPT_DIR.parent / "tools"):
        candidates.extend(sorted(folder.glob("plantuml*.jar")))

    for candidate in candidates:
        if candidate.suffix == ".jar":
            if not candidate.is_file():
                sys.exit(f"PlantUML jar not found: {candidate}")
            if not shutil.which("java"):
                sys.exit("Java was not found on PATH. Install a Java runtime (11 or newer) to run plantuml.jar.")
            return ["java", "-Djava.awt.headless=true", "-jar", str(candidate.resolve())]
        # A non-jar --plantuml value is treated as an executable (e.g. 'plantuml').
        executable = shutil.which(str(candidate)) or (
            str(candidate.resolve()) if candidate.is_file() and os.access(candidate, os.X_OK) else None)
        if executable:
            return [executable]
        sys.exit(f"PlantUML command not found: {candidate}")

    executable = shutil.which("plantuml")
    if executable:
        return [executable]
    sys.exit(
        "PlantUML was not found. Download plantuml.jar once (see README.md) and either pass "
        "--plantuml path/to/plantuml.jar, set PLANTUML_JAR, or place it in a 'tools' folder."
    )


def plantuml_version(command):
    try:
        proc = subprocess.run([*command, "-version"], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    for line in (proc.stdout + proc.stderr).splitlines():
        if line.startswith("PlantUML version"):
            return line.strip()
    return "unknown"


def write_sources(stories, image_dir):
    """Write one .puml file per diagram and return their paths."""
    image_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for story_id, (_, diagrams) in enumerate(stories, start=1):
        for run, column, code in diagrams:
            path = image_dir / f"{diagram_name(story_id, run, column)}.puml"
            path.write_text(code + "\n", encoding="utf-8")
            path.with_suffix(".png").unlink(missing_ok=True)  # never show a stale image
            paths.append(path)
    return paths


def render(command, sources):
    """Render all sources to PNG next to them; return the set of sources PlantUML
    reported errors for. PlantUML still writes a PNG showing the error message."""
    errors = set()
    by_name = {p.name: p for p in sources}
    for start in range(0, len(sources), CHUNK_SIZE):
        chunk = sources[start:start + CHUNK_SIZE]
        print(f"  rendering {start + 1}-{start + len(chunk)} of {len(sources)}", flush=True)
        proc = subprocess.run(
            [*command, "-tpng", "-charset", "UTF-8", "-nbthread", "auto", *map(str, chunk)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        # PlantUML reports syntax errors as "Error line <n> in file: <path>".
        for match in re.finditer(r"in file:\s*(.+)", proc.stdout + proc.stderr):
            name = Path(match.group(1).strip()).name
            if name in by_name:
                errors.add(by_name[name])
        if proc.returncode not in (0, 200):  # 200 = some diagrams contained errors
            print(proc.stdout + proc.stderr, file=sys.stderr)
            sys.exit(f"PlantUML failed with exit code {proc.returncode}")
    return errors


# ---------------------------------------------------------------------- report

STYLE = """
body{font-family:system-ui,sans-serif;margin:2rem;color:#222}
h1{margin-bottom:.25rem}
.meta{color:#555;font-size:.9rem}
nav{columns:12rem;font-size:.85rem;margin:1rem 0 2rem}
nav a{display:block}
section{border-top:1px solid #ddd;padding-top:1rem;margin-top:2rem}
h2{font-size:1.05rem;font-weight:600}
.grid{display:flex;flex-wrap:wrap;gap:1rem;align-items:flex-start}
figure{margin:0;border:1px solid #ccc;padding:.5rem;max-width:100%}
figure.error{border-color:#c00}
figure img{max-height:480px;max-width:100%;display:block;margin:auto}
figcaption{text-align:center;font-size:.85rem;margin-top:.25rem}
.flag{color:#c00;font-weight:600}
details{font-size:.8rem;margin-top:.25rem}
pre{white-space:pre-wrap;max-width:40rem;max-height:30rem;overflow:auto;background:#f6f6f6;padding:.5rem}
"""


def build_report(title, stories, image_dir, report_path, errors, metadata):
    sections, nav = [], []
    failed = 0
    for story_id, (story, diagrams) in enumerate(stories, start=1):
        figures = []
        for run, column, code in diagrams:
            name = diagram_name(story_id, run, column)
            source = image_dir / f"{name}.puml"
            image = source.with_suffix(".png")
            status = ""
            if source in errors:
                status = "<span class='flag'>PlantUML error</span> &middot; "
            if image.exists():
                body = (f'<img loading="lazy" src="{image.relative_to(report_path.parent).as_posix()}" '
                        f'alt="{name}">')
            else:
                body = "<p class='flag'>Not rendered</p>"
                status = status or "<span class='flag'>not rendered</span> &middot; "
            failed += bool(status)
            figures.append(
                f"<figure id='{name}' class='{'error' if status else ''}'>{body}"
                f"<figcaption>{status}Run {run} &middot; {html.escape(column)} &middot; "
                f"<code>{name}</code></figcaption>"
                f"<details><summary>PlantUML source</summary><pre>{html.escape(code)}</pre></details></figure>"
            )
        anchor = f"story-{story_id:03d}"
        nav.append(f"<a href='#{anchor}'>{story_id}. {html.escape(story[:60])}…</a>")
        sections.append(
            f"<section id='{anchor}'><h2>{story_id}. {html.escape(story)}</h2>"
            f"<div class='grid'>{''.join(figures)}</div></section>"
        )
    total = sum(len(d) for _, d in stories)
    meta = " &middot; ".join(f"{html.escape(k)}: {html.escape(str(v))}" for k, v in metadata.items())
    report_path.write_text(
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        f"<title>{html.escape(title)}</title><style>{STYLE}</style></head><body>"
        f"<h1>{html.escape(title)}</h1>"
        f"<p class='meta'>{len(stories)} user stories &middot; {total} diagrams &middot; "
        f"{failed} with errors or not rendered</p><p class='meta'>{meta}</p>"
        f"<nav>{''.join(nav)}</nav>{''.join(sections)}</body></html>",
        encoding="utf-8",
    )
    return total, failed


def build_overview(out_dir, entries):
    rows = "".join(
        f"<tr><td><a href='{html.escape(link)}'>{html.escape(name)}</a></td>"
        f"<td>{stories}</td><td>{total}</td><td>{failed}</td></tr>"
        for name, link, stories, total, failed in entries
    )
    (out_dir / "index.html").write_text(
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>Generated activity diagrams</title>"
        f"<style>{STYLE}table{{border-collapse:collapse}}td,th{{border:1px solid #ccc;padding:.3rem .8rem}}</style>"
        "</head><body><h1>Generated activity diagrams</h1><table>"
        "<tr><th>Workbook</th><th>User stories</th><th>Diagrams</th><th>Errors / not rendered</th></tr>"
        f"{rows}</table></body></html>",
        encoding="utf-8",
    )


# ------------------------------------------------------------------------ main


def main():
    parser = argparse.ArgumentParser(
        description="Render PlantUML activity diagrams per user story from Excel workbooks "
                    "and build offline HTML reports.")
    parser.add_argument("xlsx", type=Path, nargs="+", help="workbook(s), e.g. 'Diagrams per LLM/*.xlsx'")
    parser.add_argument("--out", type=Path, default=Path("diagram_visualizations"),
                        help="output folder (default: diagram_visualizations)")
    parser.add_argument("--plantuml", help="path to plantuml.jar, or a PlantUML command "
                                           "(default: $PLANTUML_JAR, tools/plantuml*.jar, or 'plantuml')")
    parser.add_argument("--sheet", help="worksheet name (default: first sheet)")
    parser.add_argument("--skip-render", action="store_true",
                        help="only rebuild the HTML reports from existing .puml/.png files")
    args = parser.parse_args()

    missing = [p for p in args.xlsx if not p.is_file()]
    if missing:
        sys.exit("Workbook(s) not found: " + ", ".join(map(str, missing)))

    command = None if args.skip_render else find_renderer(args.plantuml)
    version = plantuml_version(command) if command else "not rendered in this run"
    args.out.mkdir(parents=True, exist_ok=True)

    entries = []
    for xlsx in args.xlsx:
        print(f"{xlsx.name}:")
        columns, stories = read_workbook(xlsx, args.sheet)
        model_dir = args.out / xlsx.stem
        image_dir = model_dir / "images"
        error_log = image_dir / "render_errors.txt"
        if command:
            sources = write_sources(stories, image_dir)
            errors = render(command, sources)
            error_log.write_text("".join(f"{p.name}\n" for p in sorted(errors)), encoding="utf-8")
        else:  # reuse the error list of the last rendering run
            names = error_log.read_text(encoding="utf-8").split() if error_log.exists() else []
            errors = {image_dir / name for name in names}
        metadata = {
            "Source": xlsx.name,
            "Columns": ", ".join(columns),
            "Renderer": version,
            "Generated": datetime.date.today().isoformat(),
        }
        total, failed = build_report(f"Activity diagrams: {xlsx.stem}", stories, image_dir,
                                     model_dir / "index.html", errors, metadata)
        print(f"  {len(stories)} user stories, {total} diagrams, {failed} with errors or not rendered")
        entries.append((xlsx.stem, f"{xlsx.stem}/index.html", len(stories), total, failed))

    build_overview(args.out, entries)
    print(f"Report: {args.out / 'index.html'}")


if __name__ == "__main__":
    main()
