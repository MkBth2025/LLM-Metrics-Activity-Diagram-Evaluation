#!/usr/bin/env python3
"""Trace-Jaccard Similarity (TJS) analysis of LLM-generated PlantUML activity diagrams.

For every model x story x temperature, the two generated runs are compared by the
Jaccard similarity of their *behaviour*: the sets of execution traces each diagram
allows, and the n-grams of those traces.

Trace semantics (bounded, token-based, label-aware):
  * A trace is the sequence of activity events from start to completion. Gateways
    (decision, merge, fork, join, loop entry) are silent; termination is recorded
    as an end event (stop, kill/detach, or a dead end).
  * Activities are identified by their labels, canonicalised as sets of stemmed
    content words (the lexical label model of the GED analysis).
  * Loops are unfolded: every loop may iterate 0..L times (default L = 2), so loop
    bodies contribute traces (a simple-path abstraction would hide while bodies).
  * Fork/join is executed with token semantics: parallel branches interleave and a
    join waits for all incoming branches.

Measures (all Jaccard-type, in [0, 1], 1 = identical):
  * soft bigram TJS (primary): fuzzy Jaccard over the sets of event bigrams, with
    label similarity in the matching, so one inserted activity changes only a few
    bigrams instead of every trace;
  * exact bigram TJS: Jaccard over bigram sets with canonical label identity;
  * strict TJS: classical Jaccard over complete trace sets (secondary);
  * soft trace TJS: fuzzy Jaccard over complete traces with a label-aware edit
    similarity between traces;
  * label-free soft trace TJS: as soft trace TJS with every activity identical
    (behavioural structure only: branching, loop and trace-length patterns).
Each measure is chance-corrected with a per-model x temperature baseline of
different-story pairs.

The PlantUML parser is shared with the GED analysis (ged_analysis.py must be next to
this script or given with --ged-module). Statistics follow the DMC/GED analyses:
story-cluster bootstrap CIs, matched Friedman/Wilcoxon tests with Holm adjustment and
effect sizes, and GEE models with model x temperature interaction.

Install:   pip install numpy pandas scipy statsmodels matplotlib networkx openpyxl
Run:       python tjs_analysis.py --input GPT=UserStories_Chatgpt.xlsx --input ...
           [--ged-results ged_results/pairs.csv]   (convergent validity with GED)
Self-test: python tjs_analysis.py --self-test
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import platform
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats
from scipy.optimize import linear_sum_assignment

VERSION = 'TJS-2.0'
SILENT = {'start', 'decision', 'merge', 'loop_entry', 'fork', 'join', 'connector'}
END_EVENTS = {'stop': ('END', 'stop'), 'terminate': ('END', 'kill'), 'sink': ('END', 'dead_end')}
BOS = ('BOS', '')
MEASURES = ('soft_bigram', 'exact_bigram', 'strict', 'soft_trace', 'labelfree_trace')
G = None          # shared GED module (parser, label model, statistics), loaded at runtime


def load_ged_module(path):
    global G
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f'ged_analysis.py not found at {path} (use --ged-module)')
    spec = importlib.util.spec_from_file_location('ged_analysis_shared', path)
    module = importlib.util.module_from_spec(spec)
    sys.modules['ged_analysis_shared'] = module
    spec.loader.exec_module(module)
    for name in ('parse_diagram', 'tokens', 'normalize', 'cluster_bootstrap_means', 'run_matched_tests',
                 'matched_family', 'gee_models', 'auc', 'md_table', 'ci_cell', 'TEMPS', 'load_book'):
        if not hasattr(module, name):
            raise ImportError(f'{path} does not provide {name}; use the GED-2.0 script')
    G = module
    return path


# ---------------------------------------------------------------------------
# 1. Events and label similarity
# ---------------------------------------------------------------------------

def activity_event(label, label_free=False):
    if label_free:
        return ('A', frozenset({'action'}))
    toks = G.tokens(label)
    if not toks:                                   # label without content words
        toks = frozenset({'#' + G.normalize(label)})
    return ('A', toks)


@lru_cache(maxsize=1_000_000)
def event_similarity(e, f):
    """1 for identical events; Dice similarity of stemmed content words for activities;
    0 for different kinds (activity vs end vs begin) or different end kinds."""
    if e == f:
        return 1.0
    if e[0] != 'A' or f[0] != 'A':
        return 0.0
    a, b = e[1], f[1]
    return 2 * len(a & b) / (len(a) + len(b)) if (a or b) else 1.0


def fuzzy_jaccard(A, B, sim):
    """Fuzzy Jaccard M / (|A| + |B| - M), M = maximum-weight one-to-one matching.

    Reduces to the classical Jaccard index when sim is 0/1, is symmetric, lies in
    [0, 1] and equals 1 iff every element has a perfect partner.
    """
    A, B = list(A), list(B)
    if not A and not B:
        return 1.0
    if not A or not B:
        return 0.0
    exact = set(A) & set(B)                        # identical elements match perfectly
    ra, rb = [a for a in A if a not in exact], [b for b in B if b not in exact]
    m = float(len(exact))
    if ra and rb:
        S = np.array([[sim(a, b) for b in rb] for a in ra])
        r, c = linear_sum_assignment(-S)
        m += float(S[r, c].sum())
    return m / (len(A) + len(B) - m)


def bigram_similarity(x, y):
    return (event_similarity(x[0], y[0]) + event_similarity(x[1], y[1])) / 2


def trace_similarity(s, t):
    """1 - label-weighted Levenshtein distance / max length (substitution = 1 - event sim)."""
    if s == t:
        return 1.0
    n, m = len(s), len(t)
    prev = np.arange(m + 1, dtype=float)
    for i in range(1, n + 1):
        cur = np.empty(m + 1)
        cur[0] = i
        for j in range(1, m + 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + 1 - event_similarity(s[i - 1], t[j - 1]))
        prev = cur
    return 1.0 - prev[m] / max(n, m)


def jaccard(A, B):
    A, B = set(A), set(B)
    return 1.0 if not A and not B else len(A & B) / len(A | B)


# ---------------------------------------------------------------------------
# 2. Bounded token-game trace semantics
# ---------------------------------------------------------------------------

class TraceBudget(Exception):
    pass


def traces(g, loop_bound=2, label_free=False, max_states=300_000, max_traces=20_000):
    """Enumerate the bounded trace language of a control-flow graph.

    Each node may be entered at most loop_bound + 1 times per execution, which allows
    every loop 0..loop_bound iterations. Tokens enter nodes one at a time; silent
    nodes are processed eagerly (partial-order reduction that does not change the set
    of visible traces). Executions that deadlock (a join that never fires) or exceed
    the visit bound are discarded. Raises TraceBudget if a budget is exceeded.
    Returns (set of traces, diagnostics).
    """
    n = g.n
    succ = [[] for _ in range(n)]
    indeg = [0] * n
    for u, v, _ in g.edges:
        succ[u].append(v)
        indeg[v] += 1
    choice = [sorted(set(s)) for s in succ]                         # alternatives
    events = []
    for t, l in zip(g.types, g.labels):
        events.append(activity_event(l, label_free) if t == 'action' else
                      END_EVENTS.get(t) if t in ('stop', 'terminate') else None)
    starts = [i for i, t in enumerate(g.types) if t == 'start']
    implicit = False
    if not starts:
        starts = [i for i in range(n) if indeg[i] == 0] or [0]
        implicit = True
    cap = loop_bound + 1
    result, diag = set(), dict(states=0, deadlocks=0, pruned=0, implicit_start=implicit)

    def run(pending, waiting, visits, trace):
        diag['states'] += 1
        if diag['states'] > max_states:
            raise TraceBudget('state budget')
        if not pending:
            if waiting:
                diag['deadlocks'] += 1
            else:
                result.add(trace)
                if len(result) > max_traces:
                    raise TraceBudget('trace budget')
            return
        silent = [k for k, v in enumerate(pending) if events[v] is None]
        order = silent[:1] if silent else range(len(pending))
        for k in order:
            node = pending[k]
            rest = pending[:k] + pending[k + 1:]
            if visits[node] >= cap:
                diag['pruned'] += 1
                continue
            vis = visits[:node] + (visits[node] + 1,) + visits[node + 1:]
            t = trace + ((events[node],) if events[node] is not None else ())
            kind = g.types[node]
            if kind in ('stop', 'terminate'):
                run(rest, waiting, vis, t)
            elif kind == 'join':
                w = dict(waiting)
                w[node] = w.get(node, 0) + 1
                if w[node] < indeg[node]:
                    run(rest, tuple(sorted(w.items())), visits, trace)        # wait; not yet entered
                else:
                    del w[node]
                    nxt = choice[node]
                    if not nxt:
                        run(rest, tuple(sorted(w.items())), vis, t + (END_EVENTS['sink'],))
                    for v in nxt:
                        run(rest + (v,), tuple(sorted(w.items())), vis, t)
            elif not succ[node]:
                run(rest, waiting, vis, t + (END_EVENTS['sink'],))
            elif kind == 'fork':
                run(rest + tuple(succ[node]), waiting, vis, t)
            else:
                for v in choice[node]:
                    run(rest + (v,), waiting, vis, t)

    sys.setrecursionlimit(max(10000, sys.getrecursionlimit()))
    for s in starts:
        run((s,), (), (0,) * n, ())
    diag['n_traces'] = len(result)
    return result, diag


def bigrams(trace_set):
    out = set()
    for t in trace_set:
        seq = (BOS,) + t
        out.update(zip(seq, seq[1:]))
    return out


def profile(g, loop_bound, budgets):
    """All event sets needed for the measures of one diagram."""
    labelled, diag = traces(g, loop_bound, False, **budgets)
    free, _ = traces(g, loop_bound, True, **budgets)
    if not labelled:
        raise TraceBudget('no complete trace')
    return dict(traces=labelled, bigrams=bigrams(labelled), free_traces=free, diag=diag)


def soft_trace_jaccard(T1, T2):
    """Fuzzy Jaccard over complete traces with label-weighted edit similarity
    (vectorised Levenshtein: the in-row recurrence is solved with a cumulative min)."""
    T1, T2 = list(T1), list(T2)
    exact = set(T1) & set(T2)
    r1, r2 = [t for t in T1 if t not in exact], [t for t in T2 if t not in exact]
    m = float(len(exact))
    if r1 and r2:
        v1 = sorted({e for t in r1 for e in t}, key=repr)
        v2 = sorted({e for t in r2 for e in t}, key=repr)
        i1, i2 = {e: k for k, e in enumerate(v1)}, {e: k for k, e in enumerate(v2)}
        sub = 1.0 - np.array([[event_similarity(a, b) for b in v2] for a in v1])
        a1 = [np.array([i1[e] for e in t]) for t in r1]
        a2 = [np.array([i2[e] for e in t]) for t in r2]
        S = np.zeros((len(r1), len(r2)))
        for x, s in enumerate(a1):
            for y, t in enumerate(a2):
                C = sub[np.ix_(s, t)]
                mlen = len(t)
                j = np.arange(mlen + 1, dtype=float)
                prev = j.copy()
                for i in range(len(s)):
                    cur0 = np.empty(mlen + 1)
                    cur0[0] = i + 1
                    cur0[1:] = np.minimum(prev[1:] + 1, prev[:-1] + C[i])
                    prev = j + np.minimum.accumulate(cur0 - j)
                S[x, y] = 1.0 - prev[mlen] / max(len(s), mlen)
        r, c = linear_sum_assignment(-S)
        m += float(S[r, c].sum())
    return m / (len(T1) + len(T2) - m)


def compare_profiles(p, q, max_soft_traces=200):
    out = dict(
        soft_bigram=fuzzy_jaccard(p['bigrams'], q['bigrams'], bigram_similarity),
        exact_bigram=jaccard(p['bigrams'], q['bigrams']),
        strict=jaccard(p['traces'], q['traces']),
    )
    if max(len(p['traces']), len(q['traces'])) <= max_soft_traces:
        out['soft_trace'] = soft_trace_jaccard(p['traces'], q['traces'])
    else:
        out['soft_trace'] = np.nan
    if max(len(p['free_traces']), len(q['free_traces'])) <= max_soft_traces:
        out['labelfree_trace'] = soft_trace_jaccard(p['free_traces'], q['free_traces'])
    else:
        out['labelfree_trace'] = np.nan
    return out


# ---------------------------------------------------------------------------
# 3. Pair scoring with a common loop bound
# ---------------------------------------------------------------------------

def score_pair(g, h, loop_bound, budgets, cache):
    """Measures for one pair. Both diagrams always use the same loop bound; if either
    exceeds the budget, the bound is lowered for both (recorded)."""
    for L in range(loop_bound, 0, -1):
        try:
            p = cache.setdefault((id(g), L), None) or profile(g, L, budgets)
            cache[(id(g), L)] = p
            q = cache.setdefault((id(h), L), None) or profile(h, L, budgets)
            cache[(id(h), L)] = q
        except TraceBudget as exc:
            if str(exc) == 'no complete trace':
                return None, str(exc)
            continue
        res = compare_profiles(p, q)
        res.update(loop_bound_used=L, n_traces_1=len(p['traces']), n_traces_2=len(q['traces']),
                   n_bigrams=(len(p['bigrams']) + len(q['bigrams'])) / 2,
                   deadlocks=p['diag']['deadlocks'] + q['diag']['deadlocks'])
        return res, ''
    return None, 'trace budget exceeded at every loop bound'


# ---------------------------------------------------------------------------
# 4. Figures and report
# ---------------------------------------------------------------------------

def make_figures(desc, pairs, models, outdir):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    outdir.mkdir(exist_ok=True)
    temps = G.TEMPS
    files = []
    for metric, title, fname in (
            ('cc_soft_bigram', 'Chance-corrected soft bigram TJS (primary)', 'fig1_cc_soft_bigram.png'),
            ('cc_strict', 'Chance-corrected strict trace TJS', 'fig2_cc_strict.png')):
        sub = desc[(desc.metric == metric) & (desc.temperature != 'all')]
        fig, ax = plt.subplots(figsize=(8, 4.2))
        w = 0.8 / len(temps)
        for j, t in enumerate(temps):
            s = sub[sub.temperature == t].set_index('model').reindex(models)
            x = np.arange(len(models)) + (j - 1) * w
            ax.bar(x, s['mean'], w, yerr=np.vstack([s['mean'] - s.ci_low, s.ci_high - s['mean']]),
                   capsize=3, label=t)
        ax.set_xticks(np.arange(len(models)), models)
        ax.axhline(0, color='grey', lw=0.8)
        ax.set_ylim(min(0, sub.ci_low.min() - 0.05), 1.1)
        ax.set_title(title + ' (0 = unrelated stories, 1 = identical)', fontsize=10)
        ax.set_ylabel('Mean (95% story-cluster CI)')
        ax.legend(frameon=False, ncol=3, loc='upper center')
        fig.tight_layout()
        fig.savefig(outdir / fname, dpi=150)
        plt.close(fig)
        files.append(fname)
    ok = pairs[~pairs.failure]
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.8), sharey=True)
    for ax, col, name in ((axes[0], 'tjs_strict', 'Strict trace TJS'), (axes[1], 'tjs_soft_bigram', 'Soft bigram TJS')):
        ax.hist(ok[col], bins=np.linspace(0, 1, 21), color='tab:blue')
        ax.set_title(f'{name}: distribution over all pairs')
        ax.set_xlabel('TJS')
    axes[0].set_ylabel('Pairs')
    fig.tight_layout()
    fig.savefig(outdir / 'fig3_distributions.png', dpi=150)
    plt.close(fig)
    files.append('fig3_distributions.png')
    return files


def build_report(c):
    pairs, desc, models = c['pairs'], c['desc'], c['models']
    md, ci = G.md_table, G.ci_cell
    L = ['# Trace-Jaccard Similarity (TJS) analysis', '',
         f'Generated by `tjs_analysis.py` ({VERSION}) with the shared parser of `ged_analysis.py`. Inputs: ' +
         ', '.join(f'{m} = `{p.name}`' for m, p in c['books']) + '.',
         'Definitions are in `methodology.md`; every number is backed by a CSV in this folder.', '',
         '## 1. Trace extraction', '', md(c['extraction']), '']
    if len(c['failures']):
        L += ['Pairs without a usable trace language (scored as worst case in the primary analysis, excluded '
              'in the sensitivity analysis):', '', md(c['failures']), '']
    L += ['## 2. Chance baselines', '',
          'Baseline = mean TJS between diagrams of different user stories (same model and temperature; run 1 of '
          'one story vs run 2 of another; identical story pairs for all models). Chance-corrected TJS = '
          '(TJS − baseline) / (1 − baseline). AUC = probability that a same-story pair scores higher than a '
          'different-story pair (ties ½).', '']
    b = c['baselines']
    L += [md(b[b.measure.isin(['soft_bigram', 'strict'])][['model', 'temperature', 'measure', 'n_pairs', 'baseline', 'auc']]), '']
    L += ['## 3. Results', '',
          'Means with 95% story-cluster bootstrap CIs. CC = chance-corrected.', '']
    rows = []
    for (m, t), _ in pairs.groupby(['model', 'temperature'], sort=False):
        row = dict(model=m, temperature=t)
        for metric, name in (('cc_soft_bigram', 'CC soft bigram (primary)'), ('tjs_soft_bigram', 'Raw soft bigram'),
                             ('cc_strict', 'CC strict'), ('tjs_strict', 'Raw strict'),
                             ('strict_one', 'Strict = 1'), ('strict_zero', 'Strict = 0')):
            r = desc[(desc.metric == metric) & (desc.model == m) & (desc.temperature == t)].iloc[0]
            row[name] = ci(r)
        rows.append(row)
    rt = pd.DataFrame(rows)
    rt['model'] = pd.Categorical(rt.model, models)
    L += [md(rt.sort_values(['model', 'temperature'])), '']
    pooled = desc[desc.temperature == 'all']
    t = pd.DataFrame({'model': models})
    for metric in ('cc_soft_bigram', 'cc_exact_bigram', 'cc_strict', 'cc_soft_trace', 'cc_labelfree_trace'):
        s = pooled[pooled.metric == metric].set_index('model').reindex(models)
        t[metric] = [ci(r) for _, r in s.iterrows()]
    L += ['Pooled over temperatures, all measures (chance-corrected):', '', md(t), '']
    L += ['## 4. Hypothesis tests', '',
          'Matched tests on story-level means; Holm adjustment within each family; Kendall\'s W and matched '
          'rank-biserial r (r > 0: first level higher).', '']
    om = c['omni']
    L += [md(om[[x for x in ['family', 'metric', 'context', 'n_stories', 'chi2', 'df', 'p', 'p_holm', 'kendalls_W'] if x in om]]), '']
    pw = c['pairwise']
    sig = pw[(pw.p_holm < 0.05) & (pw.family == 'models_pooled_over_temperature') & (pw.metric == 'cc_soft_bigram')]
    L += [f"{int((pw.p_holm < 0.05).sum())} of {len(pw)} pairwise comparisons are significant after Holm adjustment "
          "(`tests_pairwise.csv`). Pooled model comparisons on the primary outcome:", '',
          md(sig[['comparison', 'mean_a', 'mean_b', 'mean_diff', 'rank_biserial', 'p_holm']]) if len(sig) else 'None significant.', '']
    tw = pw[(pw.family == 'temperatures_within_model') & (pw.p_holm < 0.05) & (pw.metric == 'cc_soft_bigram')]
    L += ['Significant temperature effects within models (primary outcome):', '',
          md(tw[['context', 'comparison', 'mean_diff', 'rank_biserial', 'p_holm']]) if len(tw) else 'None.', '']
    g = c['gee_tests']
    L += ['GEE (story clusters, exchangeable working correlation, robust SEs, sum-to-zero coding); the size-adjusted '
          'model adds log(mean number of distinct bigrams).', '',
          md(g[[x for x in ['analysis', 'outcome', 'size_adjusted', 'term', 'chi2', 'df', 'p', 'status'] if x in g]]), '']
    L += ['## 5. Sensitivity analyses', '',
          'Primary; failures excluded; loop bound L = 1; complete-trace soft TJS; label-free soft trace TJS '
          '(structure only); strict TJS.', '', md(c['sensitivity']), '', 'Pooled Friedman test across models:', '',
          md(c['sens_tests']), '']
    if c.get('validity') is not None:
        L += ['## 6. Convergent validity with GED', '',
              'Spearman correlations between TJS and the GED analysis on the same pairs.', '', md(c['validity']), '']
    L += ['## Limitations', '',
          '- Traces are bounded (each loop at most L iterations); behaviour beyond the bound is not compared.',
          '- Label matching is lexical (stemmed content words); paraphrases with different words count as different.',
          '- Guards are not evaluated: every branch is assumed feasible.',
          '- Baseline uncertainty is not propagated into the CIs of chance-corrected values.',
          '- Two runs per condition; run independence cannot be verified from the workbooks.', '']
    if c.get('figures'):
        L += ['## Figures', ''] + [f'![{f}](figures/{f})' for f in c['figures']] + ['']
    return '\n'.join(L)


METHODOLOGY = r"""# TJS methodology

## Graphs
Diagrams are parsed with the shared parser of `ged_analysis.py` (GED-2.0): control-flow multigraphs with
node types start, stop, terminate, action, decision, merge, loop_entry, fork, join, connector.

## Trace semantics
Execution is a token game. A token entering an action emits that action's event; entering stop emits
END:stop, terminate (kill/detach) END:kill, and a node without successors END:dead_end. Start, decision,
merge, loop entry, fork, join and connector nodes are silent. A decision (or any node with several
successors other than a fork) passes its token to one successor; a fork passes one token to each successor;
a join waits until it has received one token per incoming edge. Concurrent tokens interleave in every order.
A trace is complete when no tokens remain; executions that deadlock or exceed the bound are discarded.
Loop bound: every node may be entered at most L + 1 times per execution, so each loop runs 0..L iterations
(primary L = 2; sensitivity L = 1). Both diagrams of a pair always use the same bound; if a diagram exceeds the
enumeration budget, the bound is lowered for the pair and recorded. Silent nodes are processed eagerly, a
partial-order reduction that does not change the set of visible traces.

## Events
An activity event is identified by the set of stemmed content words of its label (stop-words removed), i.e.
the lexical label model of the GED analysis. Label-free variant: every activity is the same event.
Similarity of two activity events = Dice coefficient of their word sets; events of different kinds = 0.

## Measures (per pair of runs)
- Soft bigram TJS (primary): event bigrams of all traces, with a begin marker, form a set per diagram.
  Fuzzy Jaccard = M / (|A| + |B| − M), M = maximum-weight one-to-one matching with bigram similarity =
  mean event similarity of its two positions. Equals the classical Jaccard index when similarities are 0/1.
- Exact bigram TJS: classical Jaccard over the bigram sets.
- Strict TJS: classical Jaccard over the sets of complete traces.
- Soft trace TJS: fuzzy Jaccard over complete traces, trace similarity = 1 − label-weighted Levenshtein
  distance / longer length; computed when both diagrams have at most 200 traces (coverage is reported).
- Label-free soft trace TJS: soft trace TJS with every activity identical (structure only). Label-free
  bigrams are not used: with silent gateways almost every diagram has the same three bigrams.

## Chance correction and inference
For each model × temperature, K different-story pairs (run 1 of story a vs run 2 of story b; the same story
pairs for every model) give a baseline b; chance-corrected TJS = (TJS − b) / (1 − b); AUC = P(same-story TJS >
different-story TJS), ties ½. Pairs without a trace language score TJS = 0 in the primary analysis and are
excluded in sensitivity. CIs: story-cluster percentile bootstrap. Matched Friedman / Wilcoxon (Pratt) tests on
story-level means in three families (models pooled over temperatures, models within temperature,
temperatures within model), Holm-adjusted within family, with Kendall's W and matched rank-biserial r.
GEE (Gaussian, identity link, exchangeable, robust SEs, story clusters, sum-to-zero coding) for model,
temperature and interaction, with and without log(mean distinct bigrams).
"""


# ---------------------------------------------------------------------------
# 5. Self-test
# ---------------------------------------------------------------------------

def self_test():
    def P(body):
        g, err, _, _ = G.parse_diagram('@startuml\nstart\n' + body + '\nstop\n@enduml')
        assert g is not None, err
        return g

    def labels(ts):
        return {tuple(e[1] if e[0] == 'END' else ' '.join(sorted(e[1])) for e in t) for t in ts}

    # Sequence and choice.
    t, _ = traces(P(':Send mail;\nif (ok?) then (yes)\n:Approve;\nelse (no)\n:Reject;\nendif'))
    assert labels(t) == {('mail send', 'approv', 'stop'), ('mail send', 'reject', 'stop')}
    # While bodies are visible and iterate 0..L times.
    t, _ = traces(P(':a1;\nwhile (more?)\n:b1;\n:c1;\nendwhile\n:d1;'), loop_bound=2)
    assert labels(t) == {('a1', 'd1', 'stop'), ('a1', 'b1', 'c1', 'd1', 'stop'),
                         ('a1', 'b1', 'c1', 'b1', 'c1', 'd1', 'stop')}
    t1, _ = traces(P(':a1;\nwhile (more?)\n:x1;\nendwhile\n:d1;'))
    assert labels(t) != labels(t1)
    # Repeat: body at least once.
    t, _ = traces(P('repeat\n:b1;\nrepeat while (again?)'), loop_bound=1)
    assert labels(t) == {('b1', 'stop'), ('b1', 'b1', 'stop')}
    # Fork/join interleavings; join waits for both branches.
    t, _ = traces(P('fork\n:p1;\nfork again\n:q1;\nend fork\n:z1;'))
    assert labels(t) == {('p1', 'q1', 'z1', 'stop'), ('q1', 'p1', 'z1', 'stop')}
    # Stop inside a branch; kill and dead ends recorded.
    t, _ = traces(P('if (x) then (y)\n:e1;\nkill\nendif\n:f1;'))
    assert labels(t) == {('e1', 'kill'), ('f1', 'stop')}
    # Jaccard and fuzzy Jaccard properties.
    A, B = {('A', frozenset({'x'}))}, {('A', frozenset({'y'}))}
    assert fuzzy_jaccard(A, A, event_similarity) == 1 and fuzzy_jaccard(A, B, event_similarity) == 0
    e = lambda *w: ('A', frozenset(w))
    X, Y = {e('a', 'b'), e('c')}, {e('a', 'b'), e('c', 'd')}
    assert abs(fuzzy_jaccard(X, Y, event_similarity) - fuzzy_jaccard(Y, X, event_similarity)) < 1e-12
    m = 1 + 2 / 3
    assert abs(fuzzy_jaccard(X, Y, event_similarity) - m / (4 - m)) < 1e-12
    assert jaccard({1, 2}, {2, 3}) == 1 / 3
    rng = np.random.default_rng(1)
    vocab = [e('a'), e('b', 'c'), e('c'), e('d', 'a'), END_EVENTS['stop']]
    for _ in range(30):
        T1 = {tuple(vocab[k] for k in rng.integers(5, size=rng.integers(1, 6))) for _ in range(3)}
        T2 = {tuple(vocab[k] for k in rng.integers(5, size=rng.integers(1, 6))) for _ in range(3)}
        assert abs(soft_trace_jaccard(T1, T2) - fuzzy_jaccard(T1, T2, trace_similarity)) < 1e-9
    # One inserted activity: strict TJS collapses to 0, bigram TJS stays informative.
    g1 = P(':a1;\n:b1;\nif (c?) then (y)\n:d1;\nelse (n)\n:e1;\nendif')
    g2 = P(':a1;\n:x1;\n:b1;\nif (c?) then (y)\n:d1;\nelse (n)\n:e1;\nendif')
    budgets = dict(max_states=100000, max_traces=10000)
    r, _ = score_pair(g1, g2, 2, budgets, {})
    assert r['strict'] == 0 and 0.5 < r['exact_bigram'] < 1 and r['soft_bigram'] >= r['exact_bigram']
    r, _ = score_pair(g1, P(':a1;\n:b1;\nif (c?) then (y)\n:d1;\nelse (n)\n:e1;\nendif'), 2, budgets, {})
    assert all(r[k] == 1 for k in MEASURES)
    # Paraphrase with shared stems scores between exact and identity.
    r, _ = score_pair(P(':Validate request;'), P(':Validating requests;'), 2, budgets, {})
    assert r['exact_bigram'] == 1
    r, _ = score_pair(P(':Validate customer request;'), P(':Validate request;'), 2, budgets, {})
    assert r['exact_bigram'] == 0 and abs(r['soft_bigram'] - 1.8 / 2.2) < 1e-12
    print('Self-tests passed')


# ---------------------------------------------------------------------------
# 6. Main pipeline
# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--input', action='append', help='MODEL=WORKBOOK (repeat for each model)')
    ap.add_argument('--ged-module', default=str(Path(__file__).resolve().parent / 'ged_analysis.py'))
    ap.add_argument('--ged-results', help='Optional pairs.csv of the GED analysis (convergent validity)')
    ap.add_argument('--sheet', default='auto')
    ap.add_argument('--output', default='tjs_results')
    ap.add_argument('--loop-bound', type=int, default=2)
    ap.add_argument('--max-states', type=int, default=300_000)
    ap.add_argument('--max-traces', type=int, default=20_000)
    ap.add_argument('--baseline-pairs', type=int, default=300)
    ap.add_argument('--bootstrap', type=int, default=2000)
    ap.add_argument('--seed', type=int, default=2026)
    ap.add_argument('--no-figures', action='store_true')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    ged_path = load_ged_module(args.ged_module)
    if args.self_test:
        self_test()
        return
    if not args.input:
        ap.error('Supply at least one --input MODEL=WORKBOOK')
    if args.loop_bound < 1:
        ap.error('--loop-bound must be at least 1')
    books = []
    for x in args.input:
        if '=' not in x:
            ap.error(f'--input must be MODEL=WORKBOOK, got {x!r}')
        name, path = x.split('=', 1)
        books.append((name.strip(), Path(path)))
    models = [m for m, _ in books]
    if any(not m for m in models) or len(set(models)) != len(models):
        ap.error('Model labels must be non-empty and unique')
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(args.seed)
    budgets = dict(max_states=args.max_states, max_traces=args.max_traces)
    TEMPS = G.TEMPS

    d = pd.concat([G.load_book(p, m, args.sheet) for m, p in books], ignore_index=True)
    sets = [set(d[d.model == m].story_id) for m in models]
    if any(s != sets[0] for s in sets[1:]):
        raise ValueError('Workbooks contain different story sets')
    graphs, perr = {}, {}
    for r in d.itertuples():
        g, err, _, _ = G.parse_diagram(r.source)
        graphs[(r.model, r.story_id, r.temperature, r.run)] = g
        perr[(r.model, r.story_id, r.temperature, r.run)] = err
    cache = {}

    def evaluate(k1, k2):
        g, h = graphs[k1], graphs[k2]
        if g is None or h is None:
            return None, 'parse failure: ' + (perr[k1] or perr[k2])
        return score_pair(g, h, args.loop_bound, budgets, cache)

    # -- same-story pairs ---------------------------------------------------------
    print('Scoring run pairs ...', flush=True)
    rows = []
    keys = sorted({(r.model, r.story_id, r.temperature) for r in d.itertuples()})
    for k in keys:
        res, err = evaluate(k + (1,), k + (2,))
        rec = dict(model=k[0], story_id=k[1], temperature=k[2], failure=res is None, failure_reason=err)
        if res is not None:
            rec.update({f'tjs_{m}' if m in MEASURES else m: v for m, v in res.items()})
            if args.loop_bound > 1:
                r1, _ = score_pair(graphs[k + (1,)], graphs[k + (2,)], 1, budgets, cache)
                rec['tjs_soft_bigram_L1'] = r1['soft_bigram'] if r1 else np.nan
        rows.append(rec)
    pairs = pd.DataFrame(rows)
    for col in [f'tjs_{m}' for m in MEASURES] + ['tjs_soft_bigram_L1', 'n_bigrams', 'loop_bound_used']:
        if col not in pairs:
            pairs[col] = np.nan

    # -- baselines --------------------------------------------------------------------
    stories = sorted(d.story_id.unique())
    base_pairs = set()
    while len(base_pairs) < min(args.baseline_pairs, len(stories) * (len(stories) - 1)):
        a, b = rng.choice(len(stories), 2, replace=False)
        base_pairs.add((stories[a], stories[b]))
    print(f'Scoring {len(base_pairs) * len(models) * len(TEMPS)} different-story baseline pairs ...', flush=True)
    brows = []
    for m in models:
        for t in TEMPS:
            for a, b in sorted(base_pairs):
                res, err = evaluate((m, a, t, 1), (m, b, t, 2))
                if res is not None:
                    brows.append(dict(model=m, temperature=t, story_a=a, story_b=b,
                                      **{f'tjs_{k}': res[k] for k in MEASURES},
                                      tjs_soft_bigram_L1=(score_pair(graphs[(m, a, t, 1)], graphs[(m, b, t, 2)], 1, budgets, cache)[0] or {}).get('soft_bigram', np.nan)))
    base = pd.DataFrame(brows)
    baselines = []
    for (m, t), g in base.groupby(['model', 'temperature'], sort=False):
        same = pairs[(pairs.model == m) & (pairs.temperature == t) & ~pairs.failure]
        for meas in list(MEASURES) + ['soft_bigram_L1']:
            col = f'tjs_{meas}'
            baselines.append(dict(model=m, temperature=t, measure=meas, n_pairs=int(g[col].notna().sum()),
                                  baseline=float(g[col].mean()),
                                  auc=G.auc(same[col].dropna(), g[col].dropna())))
    baselines = pd.DataFrame(baselines)
    bl = baselines.set_index(['model', 'temperature', 'measure']).baseline

    # -- outcomes -------------------------------------------------------------------------
    for meas in list(MEASURES) + ['soft_bigram_L1']:
        col = f'tjs_{meas}'
        b = np.array([bl.get((r.model, r.temperature, meas), np.nan) for r in pairs.itertuples()])
        raw_sens = pairs[col].where(~pairs.failure)
        pairs[col] = raw_sens.where(~pairs.failure, 0.0)
        pairs[f'cc_{meas}'] = (pairs[col] - b) / (1 - b)
        pairs[f'cc_{meas}_sens'] = (raw_sens - b) / (1 - b)
    pairs['strict_one'] = (pairs.tjs_strict == 1).astype(float)
    pairs['strict_zero'] = (pairs.tjs_strict == 0).astype(float)
    pairs['denom'] = pairs['n_bigrams'].fillna(pairs.groupby('model')['n_bigrams'].transform('median'))

    # -- statistics -----------------------------------------------------------------------
    story_index = {s: i for i, s in enumerate(stories)}
    W = rng.multinomial(len(stories), np.full(len(stories), 1 / len(stories)), size=args.bootstrap)
    metrics = ([f'tjs_{m}' for m in MEASURES] + [f'cc_{m}' for m in MEASURES] +
               ['cc_soft_bigram_sens', 'cc_soft_bigram_L1', 'strict_one', 'strict_zero'])
    desc = pd.concat([G.cluster_bootstrap_means(pairs, mt, ['model', 'temperature'], story_index, W)
                      for mt in metrics] +
                     [G.cluster_bootstrap_means(pairs, mt, ['model'], story_index, W).assign(temperature='all')
                      for mt in metrics], ignore_index=True)
    omni, pairwise = G.run_matched_tests(pairs, models, ['cc_soft_bigram', 'cc_strict', 'cc_exact_bigram'])
    gt = []
    for outcome, label in (('cc_soft_bigram', 'primary'), ('cc_strict', 'secondary'),
                           ('cc_soft_bigram_sens', 'sensitivity'), ('cc_soft_bigram_L1', 'sensitivity'),
                           ('cc_soft_trace', 'sensitivity'), ('cc_labelfree_trace', 'sensitivity')):
        gt.append(G.gee_models(pairs, outcome, label)[0])
    gee_tests = pd.concat(gt, ignore_index=True)
    sens_defs = [('cc_soft_bigram', 'Primary'), ('cc_soft_bigram_sens', 'Failures excluded'),
                 ('cc_soft_bigram_L1', 'Loop bound 1'), ('cc_soft_trace', 'Soft trace TJS'),
                 ('cc_labelfree_trace', 'Label-free soft trace'), ('cc_strict', 'Strict TJS')]
    sens = pd.DataFrame({'model': models})
    st = []
    for metric, name in sens_defs:
        s = desc[(desc.metric == metric) & (desc.temperature == 'all')].set_index('model').reindex(models)
        sens[name] = [G.ci_cell(r) for _, r in s.iterrows()]
        st.append(G.matched_family(pairs, metric, 'model', models, 'sensitivity')[0])
    sens_tests = pd.concat(st, ignore_index=True)[['metric', 'n_stories', 'chi2', 'df', 'p', 'kendalls_W']]

    validity = None
    if args.ged_results:
        ged = pd.read_csv(args.ged_results)
        mrg = pairs.merge(ged, on=['model', 'story_id', 'temperature'], suffixes=('', '_ged'))
        vr = []
        for tjs_col in ('cc_soft_bigram', 'cc_strict', 'cc_labelfree_trace'):
            for ged_col in ('cc_full', 'cc_struct'):
                if ged_col in mrg:
                    ok = mrg[[tjs_col, ged_col]].dropna()
                    rho, p = stats.spearmanr(ok[tjs_col], ok[ged_col])
                    vr.append(dict(tjs=tjs_col, ged=ged_col, n=len(ok), spearman=rho, p=p))
        validity = pd.DataFrame(vr)
        validity.to_csv(out / 'convergent_validity.csv', index=False)

    ok = pairs[~pairs.failure]
    extraction = pd.DataFrame([dict(
        model=m, pairs=int((pairs.model == m).sum()), failures=int(pairs[pairs.model == m].failure.sum()),
        median_traces=float(np.median(np.r_[ok[ok.model == m].n_traces_1, ok[ok.model == m].n_traces_2])),
        max_traces=int(np.max(np.r_[ok[ok.model == m].n_traces_1, ok[ok.model == m].n_traces_2])),
        mean_bigrams=float(ok[ok.model == m].n_bigrams.mean()),
        reduced_loop_bound=int((ok[ok.model == m].loop_bound_used < args.loop_bound).sum()),
        pairs_with_deadlocks=int((ok[ok.model == m].deadlocks > 0).sum()))
        for m in models])
    failures = pairs[pairs.failure][['model', 'temperature', 'story_id', 'failure_reason']]

    pairs.to_csv(out / 'pairs.csv', index=False)
    base.to_csv(out / 'baseline_pairs.csv', index=False)
    baselines.to_csv(out / 'baselines.csv', index=False)
    desc.to_csv(out / 'descriptives.csv', index=False)
    omni.to_csv(out / 'tests_omnibus.csv', index=False)
    pairwise.to_csv(out / 'tests_pairwise.csv', index=False)
    gee_tests.to_csv(out / 'gee_wald_tests.csv', index=False)
    sens.to_csv(out / 'sensitivity.csv', index=False)
    extraction.to_csv(out / 'extraction.csv', index=False)
    (out / 'methodology.md').write_text(METHODOLOGY, encoding='utf-8')
    figures = [] if args.no_figures else make_figures(desc, pairs, models, out / 'figures')
    report = build_report(dict(pairs=pairs, desc=desc, models=models, books=books, extraction=extraction,
                               failures=failures, baselines=baselines, omni=omni, pairwise=pairwise,
                               gee_tests=gee_tests, sensitivity=sens, sens_tests=sens_tests,
                               validity=validity, figures=figures))
    (out / 'report.md').write_text(report, encoding='utf-8')
    import scipy
    import statsmodels
    meta = dict(version=VERSION, script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                ged_module=str(ged_path), ged_module_sha256=hashlib.sha256(ged_path.read_bytes()).hexdigest(),
                inputs=[dict(model=m, path=str(p.resolve()), sha256=hashlib.sha256(p.read_bytes()).hexdigest())
                        for m, p in books],
                options=vars(args), n_pairs=len(pairs), n_baseline_pairs=len(base),
                versions=dict(python=platform.python_version(), numpy=np.__version__, pandas=pd.__version__,
                              scipy=scipy.__version__, statsmodels=statsmodels.__version__))
    (out / 'run_metadata.json').write_text(json.dumps(meta, indent=2), encoding='utf-8')
    summary = desc[(desc.temperature == 'all') & desc.metric.isin(['cc_soft_bigram', 'cc_strict', 'tjs_soft_bigram'])]
    print(summary.pivot(index='model', columns='metric', values='mean').reindex(models).round(3).to_string())
    print(f'Report: {(out / "report.md").resolve()}')


if __name__ == '__main__':
    main()
