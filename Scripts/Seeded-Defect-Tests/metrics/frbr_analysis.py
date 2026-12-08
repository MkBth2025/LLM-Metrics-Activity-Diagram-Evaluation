#!/usr/bin/env python3
"""Forward and backward reachability (FR/BR) of LLM-generated PlantUML activity diagrams.

Each diagram is converted to its control-flow graph with the shared, validated parser
of ged_analysis.py (GED-2.0; no syntax-based exclusions). Reachability is then a
graph property with three distinct defect types:

  * Forward-reachability defect (FR): a node that cannot be reached from the entry
    (explicit start, or the first statement when start is omitted). In PlantUML
    source this is dead code, e.g. statements after stop/kill/detach, after an if
    whose branches all terminate (dead merge), or after a goto.
  * Backward-reachability defect (BR, trap): a node from which no end can be
    reached - neither an explicit termination (stop/end/kill/detach) nor the
    implicit end of a flow. In PlantUML this is a cycle without exit (e.g. a goto
    loop); while/repeat loops always have an exit edge.
  * Implicit end: a flow that simply stops without stop/end/kill/detach
    (reported separately; PlantUML accepts it, process-modelling guidelines don't).

Primary outcome: share of diagrams with any FR or BR defect. Secondary: defect type
rates, numbers of affected nodes, implicit ends, node-proportion FR/BR scores
(size-dependent, reported for comparability only), and BR_strict (only stop/end
count as ends). Because the parser repairs some malformed input as PlantUML does
(implicitly closing unclosed structures, ignoring orphan closers), repairs that
could mask a reachability defect are reported, and a sensitivity analysis counts
repaired diagrams as defective. Parse failures count as defective in the primary
analysis (reachability cannot be established) and are excluded in sensitivity.

Statistics: rates with story-cluster bootstrap and exact Clopper-Pearson CIs;
matched Friedman / Wilcoxon (Pratt) tests on story-level defect rates with Holm
adjustment and effect sizes; GEE linear-probability models (story clusters, robust
SEs) for model, temperature and interaction. Optional convergent check against the
DMC analysis (--dmc-results diagrams.csv).

Install:   pip install numpy pandas scipy statsmodels matplotlib networkx openpyxl
Run:       python frbr_analysis.py --input GPT=UserStories_Chatgpt.xlsx --input ...
           [--dmc-results dmc_results/diagrams.csv]
Self-test: python frbr_analysis.py --self-test
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import platform
import sys
from collections import deque
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

VERSION = 'FRBR-2.0'
G = None
TERMINAL = {'stop', 'terminate'}                     # stop/end and kill/detach in the GED-2.0 graph
REPAIRS = ('IMPLICIT_CLOSE', 'ORPHAN', 'DUPLICATE_ELSE', 'ELSEIF_AFTER_ELSE', 'BACKWARD_OUTSIDE_REPEAT',
           'BREAK_OUTSIDE_LOOP', 'START_WITH_OPEN_FLOW')


def load_ged_module(path):
    global G
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f'ged_analysis.py not found at {path} (use --ged-module)')
    spec = importlib.util.spec_from_file_location('ged_analysis_shared', path)
    module = importlib.util.module_from_spec(spec)
    sys.modules['ged_analysis_shared'] = module
    spec.loader.exec_module(module)
    G = module
    return path


# ---------------------------------------------------------------------------
# 1. Reachability
# ---------------------------------------------------------------------------

def bfs(seeds, adj):
    seen, queue = set(seeds), deque(seeds)
    while queue:
        for v in adj[queue.popleft()]:
            if v not in seen:
                seen.add(v)
                queue.append(v)
    return seen


def reachability(g, open_flows=()):
    """All reachability quantities of one control-flow graph. open_flows are the flows
    still open when the diagram text ends (PlantUML ends them implicitly); they are
    connected to a virtual END node, which is not counted as a diagram node."""
    n = g.n
    out = [set() for _ in range(n + 1)]
    inc = [set() for _ in range(n + 1)]
    for u, v, _ in g.edges:
        out[u].add(v)
        inc[v].add(u)
    for u, _ in open_flows:
        out[u].add(n)
        inc[n].add(u)
    starts = [i for i, t in enumerate(g.types) if t == 'start']
    entry = starts if starts else [0]                   # PlantUML starts at the first statement
    terminals = [i for i, t in enumerate(g.types) if t in TERMINAL]
    stops = [i for i, t in enumerate(g.types) if t == 'stop']
    implicit_ends = [i for i in range(n) if not out[i] and g.types[i] not in TERMINAL]
    if open_flows:
        implicit_ends.append(n)                          # virtual END of flows open at end of text
    fwd = bfs(entry, out) - {n}
    ends = terminals + implicit_ends
    bwd = (bfs(ends, inc) if ends else set()) - {n}
    bwd_strict = bfs(stops, inc) if stops else set()
    unreachable = sorted(set(range(n)) - fwd)
    traps = sorted(set(range(n)) - bwd)
    label = lambda i: f'{g.types[i]}:{g.labels[i]}' if g.labels[i] else g.types[i]
    return dict(
        n_nodes=n, n_edges=g.m, explicit_start=bool(starts), explicit_stop=bool(stops),
        n_unreachable=len(unreachable), n_trap=len(traps), n_implicit_end=len(implicit_ends),
        fr_defect=bool(unreachable), br_defect=bool(traps), implicit_end=bool(implicit_ends),
        any_defect=bool(unreachable or traps),
        br_strict_defect=len(bwd_strict) < n,
        fr_prop=len(fwd) / n, br_prop=len(bwd) / n, br_strict_prop=len(bwd_strict) / n,
        live_prop=len(fwd & bwd) / n,
        has_fork='fork' in g.types, has_jump='connector' in g.types,
        unreachable_nodes=' | '.join(label(i) for i in unreachable),
        trap_nodes=' | '.join(label(i) for i in traps))


def repairs_in(warnings):
    found = sorted({w.split(':')[0] for w in warnings.split(' | ') if w and w.startswith(REPAIRS)})
    return ' | '.join(found)


def analyse_diagram(text):
    """Parse with the shared GED-2.0 builder, keeping the flows left open at the end."""
    try:
        lines, notes = G.extract_block(text)
        builder = G.GraphBuilder(lines)
        g = builder.run()
        if g.n == 0:
            raise G.ParseError('EMPTY_GRAPH')
    except G.ParseError as exc:
        return dict(parse_ok=False, parse_error=str(exc), repairs='', extraction_notes='')
    warn = ' | '.join(dict.fromkeys(builder.warnings))
    rec = dict(parse_ok=True, parse_error='', repairs=repairs_in(warn), extraction_notes=' | '.join(notes))
    rec.update(reachability(g, builder.front))
    return rec


# ---------------------------------------------------------------------------
# 2. Statistics helpers
# ---------------------------------------------------------------------------

def clopper_pearson(k, n, alpha=0.05):
    if n == 0:
        return np.nan, np.nan
    lo = stats.beta.ppf(alpha / 2, k, n - k + 1) if k > 0 else 0.0
    hi = stats.beta.ppf(1 - alpha / 2, k + 1, n - k) if k < n else 1.0
    return float(lo), float(hi)


def rate_table(d, col, groups):
    rows = []
    for key, g in d.dropna(subset=[col]).groupby(groups, sort=False):
        key = key if isinstance(key, tuple) else (key,)
        k, n = int(g[col].sum()), len(g)
        lo, hi = clopper_pearson(k, n)
        rows.append(dict(zip(groups, key), metric=col, defective=k, n=n, rate=k / n, exact_ci_low=lo, exact_ci_high=hi))
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# 3. Report
# ---------------------------------------------------------------------------

def make_figure(rates, models, outdir):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    outdir.mkdir(exist_ok=True)
    sub = rates[(rates.metric == 'any_defect') & (rates.temperature != 'all')]
    fig, ax = plt.subplots(figsize=(8, 4.2))
    w = 0.8 / len(G.TEMPS)
    for j, t in enumerate(G.TEMPS):
        s = sub[sub.temperature == t].set_index('model').reindex(models)
        x = np.arange(len(models)) + (j - 1) * w
        ax.bar(x, 100 * s.rate, w, yerr=100 * np.vstack([s.rate - s.exact_ci_low, s.exact_ci_high - s.rate]),
               capsize=3, label=t)
    ax.set_xticks(np.arange(len(models)), models)
    ax.set_ylabel('% diagrams with a reachability defect\n(exact 95% CI)')
    ax.set_title('Forward/backward reachability defects (primary outcome)')
    ax.legend(frameon=False, ncol=3)
    fig.tight_layout()
    fig.savefig(outdir / 'fig1_defect_rate.png', dpi=150)
    plt.close(fig)
    return ['fig1_defect_rate.png']


def build_report(c):
    md = G.md_table
    models = c['models']
    L = ['# Forward and backward reachability (FR/BR) analysis', '',
         f'Generated by `frbr_analysis.py` ({VERSION}) with the shared parser of `ged_analysis.py`. Inputs: ' +
         ', '.join(f'{m} = `{p.name}`' for m, p in c['books']) + '.',
         'Definitions are in `methodology.md`; every number is backed by a CSV in this folder.', '',
         '## 1. Defect overview', '',
         'Counts of diagrams (all temperatures and runs). Rates with exact Clopper-Pearson 95% CIs are in '
         '`defect_rates.csv`.', '', md(c['overview']), '']
    L += ['## 2. Primary outcome: diagrams with any FR or BR defect', '',
          'Rate (exact 95% CI) and story-cluster bootstrap 95% CI. Exact CIs treat diagrams as independent; the '
          'bootstrap CI accounts for clustering by story but collapses to [0, 0] when a cell has no defects.', '',
          md(c['primary_table']), '']
    L += ['## 3. Defect types (pooled over temperatures)', '', md(c['type_table']), '']
    L += ['## 4. Hypothesis tests', '',
          'Matched tests on story-level defect rates (each story is a block); Holm within family; Kendall\'s W '
          'and matched rank-biserial r (r > 0: first level has the higher defect rate). With near-zero rates most '
          'stories tie; Pratt\'s method keeps ties in the ranking.', '']
    om = c['omni']
    L += [md(om[[x for x in ['family', 'metric', 'context', 'n_stories', 'chi2', 'df', 'p', 'p_holm', 'kendalls_W'] if x in om]]), '']
    pw = c['pairwise']
    sig = pw[(pw.p_holm < 0.05) & (pw.family == 'models_pooled_over_temperature') & (pw.metric == 'any_defect')]
    L += ['Significant pooled model comparisons on the primary outcome:', '',
          md(sig[['comparison', 'mean_a', 'mean_b', 'mean_diff', 'rank_biserial', 'p_holm']]) if len(sig) else 'None.', '']
    g = c['gee_tests']
    L += ['GEE linear-probability models (story clusters, exchangeable working correlation, robust SEs, sum-to-zero '
          'coding; the size-adjusted model adds log(number of nodes)). Models with zero defects make the robust '
          'covariance rank-deficient, so Wald df can be below nominal.', '',
          md(g[[x for x in ['analysis', 'outcome', 'size_adjusted', 'term', 'chi2', 'df', 'p', 'status'] if x in g]]), '']
    L += ['## 5. Sensitivity analyses', '', md(c['sensitivity']), '', 'Pooled Friedman test across models:', '',
          md(c['sens_tests'][['metric', 'n_stories', 'chi2', 'df', 'p', 'kendalls_W']]), '']
    if c.get('dmc') is not None:
        L += ['## 6. Convergent check against the DMC analysis', '',
              'Forward-reachability defects should coincide with DMC dead code (unreachable statements, including '
              'statements after a dead merge). Expected disagreements: DMC does not follow fork/join or jumps, and '
              'nodes the parser adds when it repairs unclosed structures exist only in the graph. Cases are listed '
              'in `dmc_disagreements.csv`.', '', md(c['dmc']), '']
    L += ['## 7. Defective diagrams (audit list)', '',
          'Full list with unreachable and trap nodes in `defective_diagrams.csv`. First 25:', '', md(c['audit']), '']
    L += ['## Limitations', '',
          '- Reachability is structural: guards are not evaluated, so infeasible branches count as reachable.',
          '- Fork/join is treated as ordinary edges; a join that can never fire (deadlock) is not detected.',
          '- The parser closes unclosed structures and ignores orphan closers as PlantUML does; such diagrams can '
          'show no reachability defect. They are counted in the repair columns and in the sensitivity analysis, and '
          'the DMC analysis reports them as structural violations.',
          '- Rates near zero give low power; absence of a significant difference is not evidence of equivalence.', '']
    if c.get('figures'):
        L += ['## Figures', ''] + [f'![{f}](figures/{f})' for f in c['figures']] + ['']
    return '\n'.join(L)


METHODOLOGY = r"""# FR/BR methodology

## Graph
Control-flow multigraph from the shared GED-2.0 parser (start, stop, terminate = kill/detach, action,
decision, merge, loop_entry, fork, join, connector). No syntax-based exclusions; only lexical failures
(e.g. an unterminated activity) prevent a graph.

## Definitions
Entry = all explicit start nodes, or the first statement if start is omitted (PlantUML semantics).
Ends = explicit terminations (stop/end, kill/detach) plus implicit ends: flows still open when the diagram
text ends (connected to a virtual END node that is not counted as a diagram node) and non-terminal nodes
without successors.
- FR defect: some node is not reachable from the entry. n_unreachable counts such nodes.
- BR defect (trap): some node cannot reach any end. n_trap counts such nodes.
- Any defect (primary): FR or BR defect.
- Implicit end: some flow ends without stop/end/kill/detach (secondary; not a reachability defect).
- BR_strict defect: some node cannot reach an explicit stop/end (sensitivity; conflates implicit ends,
  kill/detach and traps).
- Proportions: FR = reachable from entry / nodes; BR = can reach an end / nodes; live = both / nodes.
  They depend on diagram size (one dead node is 10% of a 10-node diagram but 2% of a 50-node one) and are
  secondary.
Which PlantUML defects produce which graph defect (verified in the self-tests): statements after stop,
end, kill or detach, after an if/switch whose branches all terminate, or after a goto -> FR; a goto
cycle without exit -> BR; a diagram or branch ending without stop -> implicit end. While/repeat loops
always have an exit edge, so they never create traps.
Repairs: the parser implicitly closes unclosed structures and ignores orphan closers/branches (as
PlantUML does). Diagrams with such repairs are flagged (`repairs`); sensitivity counts them defective.
Parse failures: defective in the primary analysis, excluded in sensitivity.

## Inference
Rates with exact Clopper-Pearson CIs (diagram level) and story-cluster percentile bootstrap CIs.
Matched Friedman / Wilcoxon signed-rank (Pratt) tests on story-level defect rates in three families
(models pooled over temperature, models within temperature, temperatures within model), Holm-adjusted
within family, with Kendall's W and matched rank-biserial r. GEE linear-probability models (Gaussian,
identity, exchangeable, robust SEs, story clusters, sum-to-zero coding) for model, temperature and their
interaction, with and without log(nodes); logistic models are not used because zero-defect cells make
them non-estimable. Optional convergent validity: agreement of FR defects with DMC unreachable statements.
"""


# ---------------------------------------------------------------------------
# 4. Self-test
# ---------------------------------------------------------------------------

def self_test():
    def R(body, wrap=True):
        text = f'@startuml\n{body}\n@enduml' if wrap else body
        rec = analyse_diagram(text)
        assert rec['parse_ok'], rec
        return rec
    r = R('start\n:a;\nif (x) then (y)\n:b;\nelse (n)\n:c;\nendif\nstop')
    assert not r['any_defect'] and r['fr_prop'] == 1 and r['br_prop'] == 1 and not r['implicit_end']
    r = R('start\n:a;\nstop\n:dead;')                                   # statement after stop
    assert r['fr_defect'] and r['n_unreachable'] == 1 and 'dead' in r['unreachable_nodes']
    r = R('start\nif (x) then (y)\nstop\nelse (n)\nkill\nendif\n:dead;\nstop')   # dead merge
    assert r['fr_defect'] and r['n_unreachable'] == 2
    r = R('start\n:a;\ndetach\n:dead;\nstop')
    assert r['fr_defect'] and not r['br_defect']
    r = R('start\nlabel L1\n:spin;\ngoto L1')                            # goto cycle without exit
    assert r['br_defect'] and r['n_trap'] >= 2 and not r['fr_defect']
    r = R('start\nwhile (more?)\n:w;\nendwhile\nstop')                   # while always has an exit
    assert not r['any_defect']
    r = R('start\nrepeat\n:w;\nrepeat while (again?)\nstop')
    assert not r['any_defect']
    r = R('start\nif (x) then (n)\nstop\nelse (y)\nrepeat\n:w;\nrepeat while (more?)\nendif')   # loop exit open at end
    assert not r['any_defect'] and r['implicit_end']
    r = R('start\n:a;\n:b;')                                            # implicit end only
    assert not r['any_defect'] and r['implicit_end'] and r['br_strict_defect']
    r = R(':a;\n:b;\nstop')                                             # start omitted: first statement is entry
    assert not r['any_defect'] and not r['explicit_start']
    r = R('start\nif (x) then (y)\n:a;')                                # repaired (implicit close)
    assert not r['any_defect'] and 'IMPLICIT_CLOSE' in r['repairs']
    r = R('start\nfork\n:p;\nfork again\n:q;\nend fork\nstop')
    assert not r['any_defect'] and r['has_fork']
    assert not analyse_diagram('@startuml\n:unterminated\n@enduml')['parse_ok']
    lo, hi = clopper_pearson(0, 30)
    assert lo == 0 and abs(hi - (1 - 0.025 ** (1 / 30))) < 1e-9
    print('Self-tests passed')


# ---------------------------------------------------------------------------
# 5. Main
# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--input', action='append', help='MODEL=WORKBOOK (repeat)')
    ap.add_argument('--ged-module', default=str(Path(__file__).resolve().parent / 'ged_analysis.py'))
    ap.add_argument('--dmc-results', help='Optional diagrams.csv of the DMC analysis')
    ap.add_argument('--sheet', default='auto')
    ap.add_argument('--output', default='frbr_results')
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
    books = []
    for x in args.input:
        if '=' not in x:
            ap.error(f'--input must be MODEL=WORKBOOK, got {x!r}')
        name, path = x.split('=', 1)
        books.append((name.strip(), Path(path)))
    models = [m for m, _ in books]
    if len(set(models)) != len(models) or any(not m for m in models):
        ap.error('Model labels must be non-empty and unique')
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(args.seed)

    d = pd.concat([G.load_book(p, m, args.sheet) for m, p in books], ignore_index=True)
    if any(set(d[d.model == m].story_id) != set(d[d.model == models[0]].story_id) for m in models):
        raise ValueError('Workbooks contain different story sets')
    d = pd.concat([d.drop(columns=['source']), pd.DataFrame([analyse_diagram(s) for s in d.source])], axis=1)
    fail = ~d.parse_ok
    d['repaired'] = d.repairs.fillna('') != ''
    for col in ('fr_defect', 'br_defect', 'any_defect', 'implicit_end', 'br_strict_defect'):
        d[f'{col}_sens'] = d[col].where(~fail).astype(float)
        d[col] = d[f'{col}_sens']                                 # defect types: undefined for parse failures
    d['any_defect'] = d.any_defect.where(~fail, 1.0)              # primary composite: parse failure = defect
    d['any_or_repaired'] = ((d.any_defect == 1) | d.repaired).astype(float)
    d['any_defect_unrepaired'] = d.any_defect_sens.where(~d.repaired)   # repaired diagrams excluded
    for col in ('fr_prop', 'br_prop', 'live_prop'):
        d[col] = d[col].where(~fail, 0.0)
    d['denom'] = d.n_nodes.fillna(d.n_nodes.median())

    # -- descriptives -----------------------------------------------------------------
    stories = sorted(d.story_id.unique())
    story_index = {s: i for i, s in enumerate(stories)}
    W = rng.multinomial(len(stories), np.full(len(stories), 1 / len(stories)), size=args.bootstrap)
    rate_cols = ['any_defect', 'fr_defect', 'br_defect', 'implicit_end', 'br_strict_defect', 'any_or_repaired',
                 'any_defect_sens', 'any_defect_unrepaired']
    rates = pd.concat([rate_table(d, c, ['model', 'temperature']) for c in rate_cols] +
                      [rate_table(d, c, ['model']).assign(temperature='all') for c in rate_cols], ignore_index=True)
    boot_metrics = rate_cols + ['fr_prop', 'br_prop', 'live_prop', 'n_unreachable', 'n_trap']
    desc = pd.concat([G.cluster_bootstrap_means(d, m, ['model', 'temperature'], story_index, W) for m in boot_metrics] +
                     [G.cluster_bootstrap_means(d, m, ['model'], story_index, W).assign(temperature='all')
                      for m in boot_metrics], ignore_index=True)

    overview = d.groupby('model').agg(
        diagrams=('parse_ok', 'size'), parse_failures=('parse_ok', lambda s: int((~s).sum())),
        any_defect=('any_defect', 'sum'), fr_defect=('fr_defect', 'sum'), br_defect=('br_defect', 'sum'),
        implicit_end=('implicit_end', 'sum'), repaired=('repaired', 'sum'),
        no_explicit_start=('explicit_start', lambda s: int((s == False).sum())),
        no_explicit_stop=('explicit_stop', lambda s: int((s == False).sum())),
        with_fork=('has_fork', lambda s: int((s == True).sum())), with_jump=('has_jump', lambda s: int((s == True).sum()))
    ).reindex(models).reset_index()
    overview.insert(5, 'defect_on_repaired', [int(((d.model == m) & (d.any_defect_sens == 1) & d.repaired).sum()) for m in models])
    for col in overview.columns[1:]:
        overview[col] = overview[col].astype(int)

    def cell(metric, model, temp):
        r = rates[(rates.metric == metric) & (rates.model == model) & (rates.temperature == temp)].iloc[0]
        b = desc[(desc.metric == metric) & (desc.model == model) & (desc.temperature == temp)].iloc[0]
        return (f"{100 * r.rate:.1f}% ({r.defective}/{r.n}) [{100 * r.exact_ci_low:.1f}, {100 * r.exact_ci_high:.1f}]",
                f"[{100 * b.ci_low:.1f}, {100 * b.ci_high:.1f}]")
    prim = []
    for m in models:
        for t in list(G.TEMPS) + ['all']:
            e, b = cell('any_defect', m, t)
            prim.append(dict(model=m, temperature=t, defect_rate_exact_ci=e, bootstrap_ci=b))
    primary_table = pd.DataFrame(prim)
    types = []
    for m in models:
        row = dict(model=m)
        for col, name in (('fr_defect', 'FR defect'), ('br_defect', 'BR defect (trap)'), ('implicit_end', 'Implicit end'),
                          ('br_strict_defect', 'BR_strict defect')):
            row[name] = cell(col, m, 'all')[0]
        for col, name in (('n_unreachable', 'Mean unreachable nodes'), ('fr_prop', 'Mean FR proportion'),
                          ('br_prop', 'Mean BR proportion')):
            r = desc[(desc.metric == col) & (desc.model == m) & (desc.temperature == 'all')].iloc[0]
            row[name] = f'{r["mean"]:.3f}'
        types.append(row)
    type_table = pd.DataFrame(types)

    # -- inference --------------------------------------------------------------------
    omni, pairwise = G.run_matched_tests(d, models, ['any_defect', 'fr_defect', 'implicit_end'])
    gt = []
    for outcome, label in (('any_defect', 'primary'), ('fr_defect', 'secondary'), ('implicit_end', 'secondary'),
                           ('any_defect_sens', 'sensitivity'), ('any_or_repaired', 'sensitivity')):
        gt.append(G.gee_models(d, outcome, label)[0])
    gee_tests = pd.concat(gt, ignore_index=True)
    sens = pd.DataFrame({'model': models})
    for col, name in (('any_defect', 'Primary (failures = defect)'), ('any_defect_sens', 'Failures excluded'),
                      ('any_or_repaired', 'Repairs counted as defects'),
                      ('any_defect_unrepaired', 'Repaired diagrams excluded'),
                      ('br_strict_defect', 'BR_strict (stop/end only)')):
        sens[name] = [cell(col, m, 'all')[0] for m in models]
    st = []
    for col in ('any_defect', 'any_defect_sens', 'any_or_repaired', 'any_defect_unrepaired'):
        st.append(G.matched_family(d, col, 'model', models, 'sensitivity')[0])
    sens_tests = pd.concat(st, ignore_index=True)

    dmc = None
    if args.dmc_results:
        x = pd.read_csv(args.dmc_results)
        m = d.merge(x[['model', 'story_id', 'temperature', 'run', 'unreachable_statements', 'n_dead_merge']],
                    on=['model', 'story_id', 'temperature', 'run'], how='inner')
        m = m[m.parse_ok]
        dead = m.unreachable_statements > 0
        fr = m.fr_defect_sens == 1
        dmc = pd.DataFrame([dict(diagrams=len(m), fr_and_dmc_dead_code=int((fr & dead).sum()),
                                 fr_only=int((fr & ~dead).sum()), dmc_only=int((~fr & dead).sum()),
                                 neither=int((~fr & ~dead).sum()),
                                 agreement=float((fr == dead).mean()), kappa=G_kappa(fr, dead))])
        dmc.to_csv(out / 'dmc_agreement.csv', index=False)
        m[fr != dead][['model', 'temperature', 'run', 'excel_row', 'repairs', 'unreachable_nodes', 'has_fork',
                       'has_jump', 'unreachable_statements']].to_csv(out / 'dmc_disagreements.csv', index=False)

    defective = d[(d.any_defect == 1) | d.repaired]
    audit = defective[['model', 'temperature', 'run', 'excel_row', 'parse_error', 'repairs', 'unreachable_nodes',
                       'trap_nodes']].head(25).fillna('')
    for col in ('unreachable_nodes', 'trap_nodes'):
        audit[col] = audit[col].str.slice(0, 70)

    d.to_csv(out / 'diagram_reachability.csv', index=False)
    defective.to_csv(out / 'defective_diagrams.csv', index=False)
    rates.to_csv(out / 'defect_rates.csv', index=False)
    desc.to_csv(out / 'descriptives.csv', index=False)
    omni.to_csv(out / 'tests_omnibus.csv', index=False)
    pairwise.to_csv(out / 'tests_pairwise.csv', index=False)
    gee_tests.to_csv(out / 'gee_wald_tests.csv', index=False)
    sens.to_csv(out / 'sensitivity.csv', index=False)
    sens_tests.to_csv(out / 'sensitivity_tests.csv', index=False)
    (out / 'methodology.md').write_text(METHODOLOGY, encoding='utf-8')
    figures = [] if args.no_figures else make_figure(rates, models, out / 'figures')
    report = build_report(dict(models=models, books=books, overview=overview, primary_table=primary_table,
                               type_table=type_table, omni=omni, pairwise=pairwise, gee_tests=gee_tests,
                               sensitivity=sens, sens_tests=sens_tests, dmc=dmc, audit=audit, figures=figures))
    (out / 'report.md').write_text(report, encoding='utf-8')
    import scipy
    import statsmodels
    meta = dict(version=VERSION, script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                ged_module=str(ged_path), ged_module_sha256=hashlib.sha256(ged_path.read_bytes()).hexdigest(),
                inputs=[dict(model=m, path=str(p.resolve()), sha256=hashlib.sha256(p.read_bytes()).hexdigest())
                        for m, p in books], options=vars(args),
                versions=dict(python=platform.python_version(), numpy=np.__version__, pandas=pd.__version__,
                              scipy=scipy.__version__, statsmodels=statsmodels.__version__))
    (out / 'run_metadata.json').write_text(json.dumps(meta, indent=2, default=str), encoding='utf-8')
    print(overview.to_string(index=False))
    print(f'Report: {(out / "report.md").resolve()}')


def G_kappa(a, b):
    a, b = np.asarray(a, bool), np.asarray(b, bool)
    po = np.mean(a == b)
    pe = a.mean() * b.mean() + (1 - a.mean()) * (1 - b.mean())
    return float((po - pe) / (1 - pe)) if pe < 1 else np.nan


if __name__ == '__main__':
    main()
