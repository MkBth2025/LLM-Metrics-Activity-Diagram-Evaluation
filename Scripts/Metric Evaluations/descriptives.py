#!/usr/bin/env python3
"""Descriptive tables of the generated diagrams (paper Tables 4 and 5).

Table 4: counts of start, stop, action, decision, merge, fork and join elements per
         generation source (decision/merge/fork/join are the source-level construct
         counts of dmc_analysis_v1_counts.py; start/stop/action come from the shared parser).
Table 5: number of nodes per diagram (mean, SD, median, min, max) from the shared parser.

Usage:
  python3 descriptives.py --input GPT=a.xlsx --input Claude=b.xlsx ... --output out_dir
         [--ged-module ged_analysis.py] [--counts dmc_v1_results/diagram_counts.csv]
"""
import argparse
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd


def load_module(path):
    spec = importlib.util.spec_from_file_location('ged_analysis', path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules['ged_analysis'] = mod
    spec.loader.exec_module(mod)
    return mod


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--input', action='append', required=True, help='MODEL=WORKBOOK (repeat)')
    ap.add_argument('--ged-module', default=str(Path(__file__).resolve().parent / 'ged_analysis.py'))
    ap.add_argument('--counts', help='diagram_counts.csv of dmc_analysis_v1_counts.py '
                                     '(default: ../dmc_v1_results next to --output)')
    ap.add_argument('--sheet', default='auto')
    ap.add_argument('--output', default='descriptives')
    a = ap.parse_args()
    out = Path(a.output)
    out.mkdir(parents=True, exist_ok=True)
    ged = load_module(a.ged_module)

    rows = []
    for spec in a.input:
        model, path = spec.split('=', 1)
        book = ged.load_book(path, model, a.sheet)
        for r in book.itertuples():
            g, err, warn, notes = ged.parse_diagram(r.source)
            t = pd.Series(g.types).value_counts() if g is not None else pd.Series(dtype=int)
            rows.append(dict(model=model, story_id=r.story_id, temperature=r.temperature, run=r.run,
                             parsed=g is not None, nodes=(g.n if g is not None else np.nan),
                             edges=(g.m if g is not None else np.nan),
                             start=int(t.get('start', 0)), stop=int(t.get('stop', 0)),
                             terminate=int(t.get('terminate', 0)), action=int(t.get('action', 0)),
                             parser_decision=int(t.get('decision', 0)), parser_merge=int(t.get('merge', 0)),
                             parser_fork=int(t.get('fork', 0)), parser_join=int(t.get('join', 0))))
    d = pd.DataFrame(rows)
    d.to_csv(out / 'diagram_nodes.csv', index=False)
    order = [s.split('=')[0] for s in a.input]

    counts_path = Path(a.counts) if a.counts else out.parent / 'dmc_v1_results' / 'diagram_counts.csv'
    c = pd.read_csv(counts_path)
    cs = c.groupby('model')[['decision', 'merge', 'fork', 'join']].sum()
    t4 = d.groupby('model')[['start', 'stop', 'terminate', 'action']].sum().join(cs).reindex(order)
    t4['stop_incl_terminate'] = t4.stop + t4.terminate
    t4 = t4[['start', 'stop', 'terminate', 'stop_incl_terminate', 'action', 'decision', 'merge', 'fork', 'join']]
    t4.to_csv(out / 'table4_elements.csv')

    p = d[d.parsed]
    t5 = p.groupby('model').nodes.agg(['mean', 'std', 'median', 'min', 'max']).reindex(order)
    t5.columns = ['mean', 'sd', 'median', 'min', 'max']
    t5.round(2).to_csv(out / 'table5_nodes.csv')
    print('Table 4 (counts over 900 diagrams per source)'); print(t4.to_string())
    print('\nTable 5 (nodes per diagram)'); print(t5.round(2).to_string())
    print(f'\nunparsed diagrams: {(~d.parsed).sum()}')


if __name__ == '__main__':
    main()
