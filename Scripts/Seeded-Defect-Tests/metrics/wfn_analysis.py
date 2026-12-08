#!/usr/bin/env python3
"""Workflow-net (WF-net) soundness of LLM-generated PlantUML activity diagrams.

Every diagram is mapped to a Petri net and its state space is explored exhaustively
(within explicit limits). No diagram is excluded for its structure: the irregular
diagrams are exactly the ones whose soundness is in question.

Mapping (control-flow graph from the shared GED-2.0 parser):
  * source place i; one place per graph edge (parallel edges keep separate places).
  * entry: each explicit start, or the first statement if start is omitted; several
    starts are alternative entries (exclusive choice from i).
  * action, decision, merge, loop entry, connector: one transition per (incoming place,
    outgoing place) pair (exclusive routing, as PlantUML draws them).
  * fork: AND-split; join: AND-join (waits for every incoming place).
  * stop/end: activity final. kill/detach, open flow ends (a flow that is still open when
    the text ends) and non-terminal nodes without successors: flow finals.
  * a node without incoming edges (dead code) keeps its transitions; their input place
    is never marked, so they are dead.

Two semantics are analysed for every diagram:
  * UML (primary): an activity final completes the whole activity, cancelling any other
    tokens; a flow final consumes its token; the activity has completed when the sink is
    marked or no token is left.
  * Classical WF-net (sensitivity): every final (activity or flow) puts a token in the
    sink place o; only the marking [o] is proper completion (van der Aalst).
Soundness (both semantics) = WF structure (every node on a path from the entry to an
end) AND option to complete (from every reachable marking a completion is reachable;
no deadlock or livelock) AND proper completion (classical only; under UML semantics
completion is proper by definition) AND no dead transitions. Guards are not evaluated,
so this is soundness under free choice and fairness. Exploration stops at explicit
marking/token limits; such diagrams are "inconclusive", never "sound".

Primary outcome: share of diagrams that are not sound under UML semantics (parse
failures count as unsound; excluded in sensitivity). Secondary: classical soundness,
each criterion separately, cancellation use, and diagrams the parser had to repair.
Validation: self-tests for every construct and for known unsound patterns, and an
implementation check that "WF structure" coincides with the FR/BR analysis.
Statistics as in the FR/BR analysis.

Requires ged_analysis.py and frbr_analysis.py in the same folder (or --ged-module /
--frbr-module).
Run:       python wfn_analysis.py --input GPT=UserStories_Chatgpt.xlsx --input ...
Self-test: python wfn_analysis.py --self-test
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import platform
import sys
from collections import deque, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

VERSION = 'WFN-2.0'
G = None
F = None            # FR/BR module (shared reachability, rate tables)


def load_modules(frbr_path, ged_path):
    global G, F
    path = Path(frbr_path).resolve()
    spec = importlib.util.spec_from_file_location('frbr_analysis_shared', path)
    module = importlib.util.module_from_spec(spec)
    sys.modules['frbr_analysis_shared'] = module
    spec.loader.exec_module(module)
    module.load_ged_module(ged_path)
    F, G = module, module.G
    return path, Path(ged_path).resolve()


class Inconclusive(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# 1. Petri net
# ---------------------------------------------------------------------------

@dataclass
class Net:
    n_places: int = 0
    transitions: list = field(default_factory=list)      # (inputs, outputs, kind, node)
    source: int = 0
    sink: int = 1

    def place(self):
        self.n_places += 1
        return self.n_places - 1

    def add(self, ins, outs, kind, node):
        self.transitions.append((tuple(sorted(ins)), tuple(sorted(outs)), kind, node))


def build_net(g, open_flows=()):
    """Petri net of a control-flow graph (see module docstring)."""
    net = Net()
    net.source, net.sink = net.place(), net.place()
    edges = list(g.edges) + [(u, None, '') for u, _ in open_flows]   # None = flow end at text end
    place_of = [net.place() for _ in edges]
    inc, out = defaultdict(list), defaultdict(list)
    for k, (u, v, _) in enumerate(edges):
        out[u].append(place_of[k])
        if v is not None:
            inc[v].append(place_of[k])
    starts = [i for i, t in enumerate(g.types) if t == 'start']
    entries = starts if starts else [0]
    for e in entries:                                     # alternative entries
        p = net.place()
        net.add([net.source], [p], 'entry', e)
        inc[e].append(p)
    for v, t in enumerate(g.types):
        ins = inc[v] or [net.place()]                     # dead code: input never marked
        outs = out[v]
        if t == 'join':
            net.add(ins, outs, 'normal', v)
        elif t == 'fork':
            for p in ins:
                net.add([p], outs, 'normal', v)
        elif t == 'stop':
            for p in ins:
                net.add([p], [], 'activity_final', v)
        elif t == 'terminate' or not outs:
            for p in ins:
                net.add([p], [], 'flow_final', v)
        else:                                             # start, action, decision, merge, loop_entry, connector
            for p in ins:
                for q in outs:
                    net.add([p], [q], 'normal', v)
    for k, (u, v, _) in enumerate(edges):                 # open flow ends are flow finals
        if v is None:
            net.add([place_of[k]], [], 'flow_final', u)
    return net


def wf_structure(g, open_flows=()):
    """Every node on a path from the entry to an end (identical to FR/BR 'no defect')."""
    r = F.reachability(g, open_flows)
    return not r['fr_defect'] and not r['br_defect'], r


# ---------------------------------------------------------------------------
# 2. State-space exploration
# ---------------------------------------------------------------------------

def explore(net, semantics, max_markings=200_000, max_tokens=50):
    """Reachability graph under 'uml' or 'classical' semantics."""
    o = net.sink
    initial = (net.source,)

    def completed(m):
        if semantics == 'uml':
            return m == (o,) or m == ()
        return m == (o,)

    def fire(m, ins, outs, kind):
        rest = list(m)
        for p in ins:
            rest.remove(p)
        if kind == 'activity_final':
            return (o,) if semantics == 'uml' else tuple(sorted(rest + [o]))
        if kind == 'flow_final':
            return tuple(sorted(rest)) if semantics == 'uml' else tuple(sorted(rest + [o]))
        return tuple(sorted(rest + list(outs)))

    seen, succ, fired = {initial}, defaultdict(set), set()
    cancel_used = False
    queue = deque([initial])
    while queue:
        m = queue.popleft()
        if completed(m) or (semantics == 'classical' and o in m):
            continue                                      # terminal markings
        counts = defaultdict(int)
        for p in m:
            counts[p] += 1
        for k, (ins, outs, kind, _) in enumerate(net.transitions):
            need = defaultdict(int)
            for p in ins:
                need[p] += 1
            if not ins or any(counts[p] < c for p, c in need.items()):
                continue
            nxt = fire(m, ins, outs, kind)
            fired.add(k)
            if semantics == 'uml' and kind == 'activity_final' and len(m) > len(ins):
                cancel_used = True
            if len(nxt) > max_tokens:
                raise Inconclusive(f'token limit {max_tokens}')
            succ[m].add(nxt)
            if nxt not in seen:
                if len(seen) >= max_markings:
                    raise Inconclusive(f'marking limit {max_markings}')
                seen.add(nxt)
                queue.append(nxt)
    done = {m for m in seen if completed(m)}
    pred = defaultdict(set)
    for m, ss in succ.items():
        for s in ss:
            pred[s].add(m)
    can_finish, q = set(done), deque(done)
    while q:
        for p in pred[q.popleft()]:
            if p not in can_finish:
                can_finish.add(p)
                q.append(p)
    improper = [m for m in seen if o in m and m != (o,)]
    deadlocks = [m for m in seen if not succ[m] and not completed(m) and not (semantics == 'classical' and o in m)]
    dead = [k for k in range(len(net.transitions)) if k not in fired]
    dead_nodes = sorted({net.transitions[k][3] for k in dead} - {net.transitions[k][3] for k in fired})
    return dict(option=can_finish == seen and bool(done), proper=not improper, no_dead=not dead,
                markings=len(seen), deadlock_markings=len(deadlocks),
                livelock_markings=len(seen - can_finish - set(deadlocks) - set(improper)),
                improper_markings=len(improper), dead_transitions=len(dead), dead_nodes=len(dead_nodes),
                cancellation_used=cancel_used)


def analyse_graph(g, open_flows=(), max_markings=200_000, max_tokens=50):
    wf, reach = wf_structure(g, open_flows)
    net = build_net(g, open_flows)
    rec = dict(wf_structure=wf, n_nodes=g.n, places=net.n_places, transitions=len(net.transitions),
               has_fork='fork' in g.types, has_jump='connector' in g.types,
               n_starts=g.types.count('start'), n_activity_finals=g.types.count('stop'),
               n_flow_finals=g.types.count('terminate') + len(open_flows))
    for sem in ('uml', 'classical'):
        try:
            r = explore(net, sem, max_markings, max_tokens)
            r['sound'] = bool(wf and r['option'] and r['proper'] and r['no_dead'])
            r['inconclusive'] = False
        except Inconclusive as exc:
            r = dict(sound=np.nan, option=np.nan, proper=np.nan, no_dead=np.nan, inconclusive=True,
                     inconclusive_reason=str(exc))
        rec.update({f'{sem}_{k}': v for k, v in r.items()})
    return rec


def analyse_diagram(text, max_markings=200_000, max_tokens=50):
    try:
        lines, notes = G.extract_block(text)
        builder = G.GraphBuilder(lines)
        g = builder.run()
        if g.n == 0:
            raise G.ParseError('EMPTY_GRAPH')
    except G.ParseError as exc:
        return dict(parse_ok=False, parse_error=str(exc), repairs='')
    warn = ' | '.join(dict.fromkeys(builder.warnings))
    rec = dict(parse_ok=True, parse_error='', repairs=F.repairs_in(warn))
    rec.update(analyse_graph(g, builder.front, max_markings, max_tokens))
    return rec


# ---------------------------------------------------------------------------
# 3. Report
# ---------------------------------------------------------------------------

def make_figure(rates, models, outdir):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    outdir.mkdir(exist_ok=True)
    sub = rates[(rates.metric.isin(['unsound_uml', 'unsound_classical'])) & (rates.temperature == 'all')]
    fig, ax = plt.subplots(figsize=(8, 4.2))
    w = 0.38
    for j, (metric, name) in enumerate((('unsound_uml', 'UML semantics (primary)'), ('unsound_classical', 'classical WF-net'))):
        s = sub[sub.metric == metric].set_index('model').reindex(models)
        x = np.arange(len(models)) + (j - 0.5) * w
        ax.bar(x, 100 * s.rate, w, yerr=100 * np.vstack([s.rate - s.exact_ci_low, s.exact_ci_high - s.rate]),
               capsize=3, label=name)
    ax.set_xticks(np.arange(len(models)), models)
    ax.set_ylabel('% diagrams not sound (exact 95% CI)')
    ax.set_title('Workflow-net soundness violations, pooled over temperatures')
    ax.legend(frameon=False)
    fig.tight_layout()
    fig.savefig(outdir / 'fig1_unsound_rate.png', dpi=150)
    plt.close(fig)
    return ['fig1_unsound_rate.png']


def build_report(c):
    md = G.md_table
    L = ['# Workflow-net soundness analysis', '',
         f'Generated by `wfn_analysis.py` ({VERSION}) with the shared parser of `ged_analysis.py`. Inputs: ' +
         ', '.join(f'{m} = `{p.name}`' for m, p in c['books']) + '.',
         'Definitions are in `methodology.md`; every number is backed by a CSV in this folder. No diagram is excluded '
         'for its structure.', '', '## 1. Overview (counts of diagrams)', '', md(c['overview']), '',
         '## 2. Primary outcome: not sound under UML semantics', '',
         'Rate with exact Clopper-Pearson 95% CI and story-cluster bootstrap CI (the latter collapses to [0, 0] for '
         'cells without violations).', '', md(c['primary_table']), '',
         '## 3. Soundness criteria (pooled over temperatures)', '',
         'Each column counts diagrams violating that criterion. Under UML semantics completion is proper by definition '
         '(activity finals cancel other tokens); `cancellation used` counts diagrams in which an activity final can fire '
         'while other branches are still active.', '', md(c['criteria']), '',
         '## 4. Hypothesis tests', '',
         'Matched tests on story-level violation rates; Holm within family; Kendall\'s W and matched rank-biserial r. '
         'With near-zero rates most stories tie, so power is low.', '']
    om = c['omni']
    L += [md(om[[x for x in ['family', 'metric', 'context', 'n_stories', 'chi2', 'df', 'p', 'p_holm', 'kendalls_W'] if x in om]]), '']
    pw = c['pairwise']
    sig = pw[(pw.p_holm < 0.05) & (pw.family == 'models_pooled_over_temperature')]
    L += ['Significant pooled model comparisons:', '',
          md(sig[['metric', 'comparison', 'mean_a', 'mean_b', 'mean_diff', 'rank_biserial', 'p_holm']]) if len(sig) else 'None.', '']
    g = c['gee_tests']
    L += ['GEE linear-probability models (story clusters, exchangeable, robust SEs, sum-to-zero coding; size-adjusted '
          'models add log(nodes)). Models with zero violations make the robust covariance rank-deficient (df below '
          'nominal).', '', md(g[[x for x in ['analysis', 'outcome', 'size_adjusted', 'term', 'chi2', 'df', 'p', 'status'] if x in g]]), '']
    L += ['## 5. Sensitivity analyses', '', md(c['sensitivity']), '']
    L += ['## 6. Implementation check', '',
          'WF structure must coincide with the absence of FR/BR defects (it is computed with the same reachability code '
          'on the same graph) and every diagram without a structural defect, fork or jump is block-structured and must be '
          'sound under UML semantics.', '', md(c['check']), '']
    L += ['## 7. Unsound diagrams (audit list)', '', 'Full list in `unsound_diagrams.csv`. First 25:', '', md(c['audit']), '']
    L += ['## Limitations', '',
          '- Guards are not evaluated: soundness holds under free choice and fairness (every loop can exit).',
          '- Actions with several incoming flows are exclusive merges (PlantUML drawing semantics), not UML 2 implicit joins.',
          '- The parser repairs unclosed structures as PlantUML does; repaired diagrams are flagged and examined in the sensitivity analysis.',
          '- Violation rates are close to zero, so differences between models have low power.', '']
    if c.get('figures'):
        L += ['## Figures', ''] + [f'![{f}](figures/{f})' for f in c['figures']] + ['']
    return '\n'.join(L)


METHODOLOGY = r"""# WF-net methodology

## Graph and net
Control-flow graph from the shared GED-2.0 parser (no syntax-based exclusions) with the flows still open at the
end of the text. Petri net: source place i; one place per graph edge (parallel edges kept); entry transitions
i -> start (one per explicit start: alternative entries; the first statement if start is omitted); action,
decision, merge, loop entry and connector nodes: one transition per (incoming, outgoing) place pair; fork: one
transition per incoming place producing a token on every outgoing place; join: one transition consuming all
incoming places; stop/end: activity-final transitions; kill/detach, open flow ends and non-terminal nodes without
successors: flow-final transitions; a node without incoming edges gets an input place that is never marked.

## Semantics
- UML (primary): firing an activity final yields the final marking [o] whatever other tokens exist (cancellation);
  a flow final removes its token; completed markings are [o] and the empty marking.
- Classical WF-net (sensitivity): activity and flow finals put a token in o; the only completed marking is [o];
  any reachable marking with o and another token is improper completion.

## Soundness
WF structure: every node lies on a path from the entry to an end (graph reachability, identical to the FR/BR
analysis). Option to complete: a completed marking is reachable from every reachable marking (deadlocks: markings
without enabled transitions that are not completed; livelocks: other markings from which completion is
unreachable). Proper completion: no marking contains o with another token (classical). No dead transitions: every
transition fires in some reachable marking. Sound = all criteria hold. The full reachability graph is built
breadth-first; if it exceeds 200,000 markings or 50 tokens the diagram is inconclusive (reported separately;
excluded from rates, counted as unsound in a sensitivity analysis). Guards are ignored (free choice, fairness).

## Outcomes and inference
Primary: not sound under UML semantics (parse failure = not sound). Secondary: not sound under classical
semantics; each criterion; cancellation used. Sensitivity: parse failures excluded; repaired diagrams counted as
unsound; repaired diagrams excluded; inconclusive counted as unsound. Rates with exact Clopper-Pearson and
story-cluster bootstrap CIs; matched Friedman / Wilcoxon (Pratt) on story-level rates (Holm within family,
Kendall's W, rank-biserial r); GEE linear-probability models for model, temperature and interaction.
"""


# ---------------------------------------------------------------------------
# 4. Self-test
# ---------------------------------------------------------------------------

def self_test():
    def A(body, start=True, stop=True):
        text = '@startuml\n' + ('start\n' if start else '') + body + ('\nstop' if stop else '') + '\n@enduml'
        rec = analyse_diagram(text)
        assert rec['parse_ok'], rec
        return rec
    for body in (':A;', 'if (x) then (yes)\n:A;\nelse (no)\n:B;\nendif', 'while (x) is (yes)\n:A;\nendwhile (no)',
                 'repeat\n:A;\nrepeat while (x)', 'fork\n:A;\nfork again\n:B;\nend fork',
                 'switch (s)\ncase (a)\n:A;\ncase (b)\n:B;\nendswitch',
                 'if (x) then (yes)\n:A;\nstop\nelse (no)\n:B;\nendif'):
        r = A(body)
        assert r['uml_sound'] and r['classical_sound'], (body, r)
    r = A(':A;\n:B;', stop=False)                                   # open end: flow final
    assert r['uml_sound'] and r['classical_sound']
    r = A(':A;', start=False)                                       # no start: first statement is the entry
    assert r['uml_sound']
    r = A(':A;\nstop\n:dead;')                                      # dead code
    assert not r['wf_structure'] and not r['uml_no_dead'] and not r['uml_sound']
    r = A('label L1\n:spin;\ngoto L1', stop=False)                  # livelock
    assert not r['uml_option'] and not r['uml_sound']
    r = A('fork\n:A;\nkill\nfork again\n:B;\nend fork')             # killed branch never reaches the join
    assert r['uml_sound'] and not r['classical_proper']                 # (UML) sound; classical: extra sink token
    r = A('fork\n:A;\nstop\nfork again\n:B;\nend fork\n:C;')         # activity final inside a fork
    assert r['uml_cancellation_used'] and not r['classical_proper'] and not r['classical_sound']
    r = A('fork\n:A;\nfork again\n:B;\nend fork', stop=False)        # concurrent flow ends: fine under UML
    assert r['uml_sound']
    # Net-level counterexamples (independent of the parser).
    n = Net()
    n.source, n.sink = n.place(), n.place()
    a, b = n.place(), n.place()
    n.add([n.source], [a], 'normal', 0)
    n.add([n.source], [b], 'normal', 1)
    n.add([a, b], [], 'activity_final', 2)                          # XOR split followed by AND join
    r = explore(n, 'uml')
    assert not r['option'] and r['deadlock_markings'] == 2 and not r['no_dead']
    try:
        explore(n, 'uml', max_markings=1)
    except Inconclusive:
        pass
    else:
        raise AssertionError('expected inconclusive')
    print('Self-tests passed')


# ---------------------------------------------------------------------------
# 5. Main
# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    here = Path(__file__).resolve().parent
    ap.add_argument('--input', action='append', help='MODEL=WORKBOOK (repeat)')
    ap.add_argument('--frbr-module', default=str(here / 'frbr_analysis.py'))
    ap.add_argument('--ged-module', default=str(here / 'ged_analysis.py'))
    ap.add_argument('--sheet', default='auto')
    ap.add_argument('--output', default='wfn_results')
    ap.add_argument('--max-markings', type=int, default=200_000)
    ap.add_argument('--max-tokens', type=int, default=50)
    ap.add_argument('--bootstrap', type=int, default=2000)
    ap.add_argument('--seed', type=int, default=2026)
    ap.add_argument('--no-figures', action='store_true')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    frbr_path, ged_path = load_modules(args.frbr_module, args.ged_module)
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
    d = pd.concat([d.drop(columns=['source']),
                   pd.DataFrame([analyse_diagram(s, args.max_markings, args.max_tokens) for s in d.source])], axis=1)
    fail = ~d.parse_ok
    d['repaired'] = d.repairs.fillna('') != ''
    for sem in ('uml', 'classical'):
        if f'{sem}_inconclusive' not in d:
            d[f'{sem}_inconclusive'] = False
        d[f'{sem}_inconclusive'] = d[f'{sem}_inconclusive'].fillna(False).astype(bool)
        snd = d[f'{sem}_sound'].astype(float)
        d[f'unsound_{sem}_sens'] = (1 - snd).where(~fail)                       # NaN if parse failure / inconclusive
        d[f'unsound_{sem}'] = d[f'unsound_{sem}_sens'].where(~fail, 1.0)       # parse failure = unsound
        for crit in ('option', 'proper', 'no_dead'):
            d[f'viol_{sem}_{crit}'] = (1 - d[f'{sem}_{crit}'].astype(float)).where(~fail)
        d[f'unsound_{sem}_incl_inconclusive'] = d[f'unsound_{sem}'].where(~d[f'{sem}_inconclusive'], 1.0)
    d['viol_wf_structure'] = (~d.wf_structure.astype(bool)).astype(float).where(~fail)
    d['uml_cancellation'] = d.uml_cancellation_used.astype(float).where(~fail)
    d['unsound_or_repaired'] = ((d.unsound_uml == 1) | d.repaired).astype(float)
    d['unsound_unrepaired'] = d.unsound_uml_sens.where(~d.repaired)
    d['denom'] = d.n_nodes.fillna(d.n_nodes.median())

    stories = sorted(d.story_id.unique())
    story_index = {s: i for i, s in enumerate(stories)}
    W = rng.multinomial(len(stories), np.full(len(stories), 1 / len(stories)), size=args.bootstrap)
    rate_cols = ['unsound_uml', 'unsound_classical', 'unsound_uml_sens', 'viol_wf_structure', 'viol_uml_option',
                 'viol_uml_no_dead', 'viol_classical_option', 'viol_classical_proper', 'viol_classical_no_dead',
                 'uml_cancellation', 'unsound_or_repaired', 'unsound_unrepaired', 'unsound_uml_incl_inconclusive']
    rates = pd.concat([F.rate_table(d, c, ['model', 'temperature']) for c in rate_cols] +
                      [F.rate_table(d, c, ['model']).assign(temperature='all') for c in rate_cols], ignore_index=True)
    desc = pd.concat([G.cluster_bootstrap_means(d, m, ['model', 'temperature'], story_index, W) for m in rate_cols] +
                     [G.cluster_bootstrap_means(d, m, ['model'], story_index, W).assign(temperature='all') for m in rate_cols],
                     ignore_index=True)

    def cell(metric, model, temp, boot=False):
        r = rates[(rates.metric == metric) & (rates.model == model) & (rates.temperature == temp)]
        if r.empty:
            return '–'
        r = r.iloc[0]
        s = f"{100 * r.rate:.1f}% ({r.defective}/{r.n}) [{100 * r.exact_ci_low:.1f}, {100 * r.exact_ci_high:.1f}]"
        if boot:
            b = desc[(desc.metric == metric) & (desc.model == model) & (desc.temperature == temp)].iloc[0]
            return s, f'[{100 * b.ci_low:.1f}, {100 * b.ci_high:.1f}]'
        return s
    overview = pd.DataFrame([dict(
        model=m, diagrams=int((d.model == m).sum()), parse_failures=int((fail & (d.model == m)).sum()),
        unsound_uml=int(d[d.model == m].unsound_uml.sum()), unsound_classical=int(d[d.model == m].unsound_classical.sum()),
        inconclusive=int((d[d.model == m].uml_inconclusive | d[d.model == m].classical_inconclusive).sum()),
        with_fork=int((d[d.model == m].has_fork == True).sum()), with_flow_finals=int((d[d.model == m].n_flow_finals > 0).sum()),
        repaired=int(d[d.model == m].repaired.sum())) for m in models])
    prim = []
    for m in models:
        for t in list(G.TEMPS) + ['all']:
            e, b = cell('unsound_uml', m, t, boot=True)
            prim.append(dict(model=m, temperature=t, not_sound_exact_ci=e, bootstrap_ci=b))
    primary_table = pd.DataFrame(prim)
    criteria = pd.DataFrame([dict(model=m, **{name: cell(col, m, 'all') for col, name in (
        ('viol_wf_structure', 'WF structure'), ('viol_uml_option', 'Option to complete (UML)'),
        ('viol_uml_no_dead', 'Dead transitions'), ('uml_cancellation', 'Cancellation used (UML)'),
        ('viol_classical_option', 'Option (classical)'), ('viol_classical_proper', 'Proper completion (classical)'),
        ('unsound_classical', 'Not sound (classical)'))}) for m in models])

    omni, pairwise = G.run_matched_tests(d, models, ['unsound_uml', 'unsound_classical'])
    gt = []
    for outcome, label in (('unsound_uml', 'primary'), ('unsound_classical', 'secondary'),
                           ('unsound_uml_sens', 'sensitivity'), ('unsound_or_repaired', 'sensitivity')):
        gt.append(G.gee_models(d, outcome, label)[0])
    gee_tests = pd.concat(gt, ignore_index=True)
    sens = pd.DataFrame([dict(model=m, **{name: cell(col, m, 'all') for col, name in (
        ('unsound_uml', 'Primary'), ('unsound_uml_sens', 'Parse failures excluded'),
        ('unsound_or_repaired', 'Repairs counted as unsound'), ('unsound_unrepaired', 'Repaired diagrams excluded'),
        ('unsound_uml_incl_inconclusive', 'Inconclusive counted as unsound'), ('unsound_classical', 'Classical semantics'))})
        for m in models])

    ok = d[d.parse_ok]
    frbr_defect = ok.apply(lambda r: not r.wf_structure, axis=1)
    simple = ok[(ok.wf_structure == True) & (ok.has_fork == False) & (ok.has_jump == False) & ~ok.repaired]
    check = pd.DataFrame([dict(
        diagrams=len(ok), wf_structure_violations=int(frbr_defect.sum()),
        block_structured_simple=len(simple), simple_but_unsound_uml=int((simple.uml_sound == False).sum()),
        inconclusive=int((ok.uml_inconclusive | ok.classical_inconclusive).sum()))])

    unsound = d[(d.unsound_uml == 1) | (d.unsound_classical == 1)]
    audit_cols = ['model', 'temperature', 'run', 'excel_row', 'parse_error', 'repairs', 'wf_structure', 'uml_option',
                  'uml_no_dead', 'uml_cancellation_used', 'classical_proper', 'classical_option']
    audit = unsound[audit_cols].head(25).fillna('')

    d.to_csv(out / 'diagram_soundness.csv', index=False)
    unsound.to_csv(out / 'unsound_diagrams.csv', index=False)
    rates.to_csv(out / 'rates.csv', index=False)
    desc.to_csv(out / 'descriptives.csv', index=False)
    omni.to_csv(out / 'tests_omnibus.csv', index=False)
    pairwise.to_csv(out / 'tests_pairwise.csv', index=False)
    gee_tests.to_csv(out / 'gee_wald_tests.csv', index=False)
    sens.to_csv(out / 'sensitivity.csv', index=False)
    (out / 'methodology.md').write_text(METHODOLOGY, encoding='utf-8')
    figures = [] if args.no_figures else make_figure(rates, models, out / 'figures')
    report = build_report(dict(books=books, overview=overview, primary_table=primary_table, criteria=criteria,
                               omni=omni, pairwise=pairwise, gee_tests=gee_tests, sensitivity=sens, check=check,
                               audit=audit, figures=figures))
    (out / 'report.md').write_text(report, encoding='utf-8')
    import scipy
    import statsmodels
    meta = dict(version=VERSION, script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                frbr_module_sha256=hashlib.sha256(frbr_path.read_bytes()).hexdigest(),
                ged_module_sha256=hashlib.sha256(ged_path.read_bytes()).hexdigest(),
                inputs=[dict(model=m, path=str(p.resolve()), sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for m, p in books],
                options=vars(args), versions=dict(python=platform.python_version(), numpy=np.__version__,
                                                  pandas=pd.__version__, scipy=scipy.__version__,
                                                  statsmodels=statsmodels.__version__))
    (out / 'run_metadata.json').write_text(json.dumps(meta, indent=2, default=str), encoding='utf-8')
    print(overview.to_string(index=False))
    print(f'Report: {(out / "report.md").resolve()}')


if __name__ == '__main__':
    main()
