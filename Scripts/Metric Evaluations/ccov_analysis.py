#!/usr/bin/env python3
"""Condition Coverage (CCov) of LLM-generated PlantUML activity diagrams.

CCov asks: are the conditions a user story states ("notify users WHEN a reserved book
becomes available", "restrict access UNLESS payment is made", "invite UP TO 15
estimators", "approve ads BEFORE publication") represented in the diagram, and do
they control the requested behaviour?

Each condition is scored on a graded scale (documented in CODEBOOK.md):
  L0  not represented
  L1  predicate represented somewhere in the diagram (decision, guard or action label)
  L2  represented as control flow: for conditional/quantitative conditions a decision
      (or loop) with an alternative path; for temporal conditions (before/after/upon/
      during/until) the requested behaviour is ordered correctly relative to the event
  L3  controls the requested behaviour: the behaviour lies on a branch of that decision
      (temporal conditions: as L2)
Primary outcome: CCov = share of a diagram's conditions reaching L2. Secondary: L1 and
L3 rates and the graded score (mean level / 3). Polarity is judged by human coders.

Pipeline
  * Condition inventory (one per story, shared across models): conditional clauses
    (if/when/whenever/unless/once/until/as soon as/in case), temporal prepositional
    phrases (before/after/upon/during/until) and quantitative constraints (up to N, more
    than N, at least/most N, beyond/exceed ...) in the "I want" clause, each linked to the
    requested behaviour it modifies. Only stories with conditions are eligible.
  * Evidence: every node of the control-flow graph from the shared GED-2.0 parser
    (decisions with their guard labels, loop conditions, actions); coders may cite any node.
  * Automatic scoring with the lexical-semantic label model of the RAC analysis
    (WordNet synonyms/derivations, comparator words <-> symbols, numeric literals).
  * Chance baseline: each diagram scored against another story's conditions.
  * Validation: inventory review sheet; blinded, shuffled annotation sheet (stratified by
    model and automatic level) with a flagged double-coding subset. With
    --inventory-review / --annotations (one or two coders) the script reports extraction
    precision/recall, inter-coder agreement (weighted kappa on levels, kappa per level)
    and agreement of the automatic levels with the human consensus, and uses the reviewed
    inventory. Without them the report states that results are unvalidated.
Statistics follow the DMC/GED/TJS/RAC/FR-BR analyses.

Requires rac_analysis.py and ged_analysis.py in the same folder (or --rac-module/--ged-module).
Install:   pip install numpy pandas scipy statsmodels matplotlib networkx openpyxl spacy nltk
           python -m spacy download en_core_web_sm
           python -c "import nltk; nltk.download('wordnet'); nltk.download('omw-1.4')"
Run:       python ccov_analysis.py --input GPT=UserStories_Chatgpt.xlsx --input ...
           [--inventory-review reviewed.csv] [--annotations coder1.csv [coder2.csv]]
Self-test: python ccov_analysis.py --self-test
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import platform
import re
import sys
from collections import deque
from dataclasses import dataclass, asdict
from pathlib import Path

import numpy as np
import pandas as pd

VERSION = 'CCOV-2.0'
R = None            # RAC module (label model, requirement extraction); R.G = GED module
CONDITIONAL = {'if', 'when', 'whenever', 'unless', 'once', 'until'}
TEMPORAL = {'before', 'after', 'upon', 'during', 'until'}
TRIGGER = {'when', 'whenever', 'once', 'as'}
NEGATIVE = {'unless', 'not', 'no', 'never', 'without', 'cannot'}
AUX_WORDS = {'am', 'is', 'are', 'was', 'were', 'be', 'been', 'being', 'become', 'becomes', 'get', 'gets'}
COMPARATOR = {'exceed': 'GT', 'exceeds': 'GT', 'exceeded': 'GT', 'exceeding': 'GT', 'over': 'GT', 'above': 'GT',
              'beyond': 'GT', 'more': 'GT', 'greater': 'GT', 'higher': 'GT', 'max': 'LE', 'maximum': 'LE',
              'below': 'LT', 'under': 'LT', 'less': 'LT', 'fewer': 'LT', 'lower': 'LT', 'min': 'GE',
              'minimum': 'GE', 'least': 'GE', 'most': 'LE', 'reach': 'GE', 'reached': 'GE', 'full': 'GE',
              'limit': 'LE', 'capacity': 'LE'}
SYMBOLS = [('>=', 'GE'), ('<=', 'LE'), ('≥', 'GE'), ('≤', 'LE'), ('>', 'GT'), ('<', 'LT'), ('==', 'EQ'), ('=', 'EQ')]
QUANT_RE = re.compile(r'\b(up\s+to\s+\d+|more\s+than\s+\d+|less\s+than\s+\d+|at\s+(?:least|most)\s+\d+|'
                      r'(?:maximum|minimum)\s+(?:of\s+)?\d+|no\s+more\s+than\s+\d+)\s*([a-z]+)?', re.I)
PREP_RE = re.compile(r'\b(before|after|upon|during|until|beyond|unless)\s+(.+?)(?=,|;|\.|$|\s+so\s+that\b|'
                     r'\s+and\s+(?:then\s+)?[a-z]+\s+(?:the|a|an|my|them|it|their)\b)', re.I)


def load_modules(rac_path, ged_path):
    global R
    path = Path(rac_path).resolve()
    spec = importlib.util.spec_from_file_location('rac_analysis_shared', path)
    module = importlib.util.module_from_spec(spec)
    sys.modules['rac_analysis_shared'] = module
    spec.loader.exec_module(module)
    module.load_resources(ged_path)
    R = module
    return path, Path(ged_path).resolve()


# ---------------------------------------------------------------------------
# 1. Condition inventory
# ---------------------------------------------------------------------------

@dataclass
class Condition:
    cond_id: str
    kind: str                   # conditional | temporal | quantitative
    marker: str
    predicate: str
    words: tuple                # normalised content words (comparators canonicalised alongside)
    numbers: tuple
    negative: bool
    behaviour_verb: str = ''
    behaviour_object: str = ''
    rule: str = ''


def predicate_words(text):
    toks, nums = [], []
    for w in R.words(text):
        if w.isdigit():
            nums.append(w)
            continue
        if w in R.STOP or w in AUX_WORDS or w in CONDITIONAL | TEMPORAL or len(w) < 2:
            continue
        toks.append(R.norm(w))
    return tuple(dict.fromkeys(toks)), tuple(dict.fromkeys(nums))


def make_condition(kind, marker, predicate, rule, behaviour=None):
    predicate = re.sub(r'\s+', ' ', predicate).strip(' ,.')
    words, nums = predicate_words(predicate)
    negative = marker.lower() == 'unless' or bool(NEGATIVE & set(R.words(predicate)))
    c = Condition('', kind, marker.lower(), predicate, words, nums, negative, rule=rule)
    if behaviour is not None:
        c.behaviour_verb, c.behaviour_object = behaviour.verb, behaviour.object_text
    return c


def story_conditions(story):
    """Conditions of the goal clause, each linked to the requested behaviour it modifies."""
    goal, _ = R.split_story(story)
    if goal is None:
        return [], []
    reqs = [r for r in R.story_requirements(story)[0] if r.source == 'goal']
    first = goal.split()[0].lower() if goal.split() else ''
    verb_initial = bool(R.WN.synsets(first, 'v')) and first not in ('the', 'a', 'an', 'my', 'our', 'all')
    doc = R.NLP(('I ' if verb_initial else 'I want ') + goal)

    def behaviour_for(token):
        head = token.head
        while head.pos_ not in ('VERB', 'AUX') and head.head is not head:
            head = head.head
        lemma = head.lemma_.lower()
        match = next((r for r in reqs if r.verb == lemma), None)
        if match is not None or head.pos_ not in ('VERB', 'AUX') or lemma in ('want', 'be'):
            return match or (reqs[0] if reqs else None)
        objs = R.verb_frames(head)                       # e.g. xcomp "to receive notifications when ..."
        obj = R.np_parts(objs[0])[2] if objs else ''
        return R.requirement_from_text('B', 'goal', lemma, obj, 'condition_head')

    conds, spans = [], []
    for t in doc:
        if t.dep_ != 'advcl':
            continue
        marks = [c for c in t.children if c.dep_ in ('mark', 'advmod') and c.lower_ in CONDITIONAL | {'as'}]
        if not marks:
            continue
        mark = marks[0]
        # Exclude coordinated verb phrases that are new requested actions ("... and place them in a queue").
        blocked = {x.i for c in t.children if c.dep_ == 'conj' and c.pos_ == 'VERB'
                   and any(g.dep_ in ('dobj', 'obj') for g in c.children) for x in c.subtree}
        if blocked:
            blocked |= {c.i for c in t.children if c.dep_ == 'cc'}
        toks = [x for x in t.subtree if x.i not in blocked and x.i != mark.i]
        text = ' '.join(x.text for x in toks)
        kind = 'temporal' if mark.lower_ in ('until',) else 'conditional'
        conds.append(make_condition(kind, mark.lower_, text, 'clause', behaviour_for(t)))
        spans.append(text.lower())
    for m in PREP_RE.finditer(goal):
        marker, text = m.group(1).lower(), m.group(2)
        if any(text.lower()[:20] in s or s[:20] in text.lower() for s in spans):
            continue                                            # already captured as a clause
        if marker == 'unless':
            kind = 'conditional'
        elif marker == 'beyond':
            kind = 'quantitative'
        else:
            kind = 'temporal'
        tok = next((x for x in doc if x.lower_ == marker), None)
        conds.append(make_condition(kind, marker, text, 'preposition', behaviour_for(tok) if tok is not None else
                                    (reqs[0] if reqs else None)))
        spans.append(text.lower())
    for m in QUANT_RE.finditer(goal):
        text = m.group(0)
        if any(text.lower() in s for s in spans):
            continue
        conds.append(make_condition('quantitative', m.group(1).split()[0], text, 'quantity',
                                    reqs[0] if reqs else None))
        spans.append(text.lower())
    if re.search(r'\bexceed\w*\b', goal, re.I) and not any('exceed' in s for s in spans):
        m = re.search(r'\b(exceed\w*\s+[^,;.]+)', goal, re.I)
        conds.append(make_condition('quantitative', 'exceed', m.group(1), 'exceed', reqs[0] if reqs else None))
    out = []
    for c in conds:
        if not c.words and not c.numbers:
            continue
        c.cond_id = f'C{len(out) + 1}'
        out.append(c)
    return out, reqs


def condition_from_text(cond_id, kind, predicate, behaviour, marker=''):
    c = make_condition(kind or 'conditional', marker or kind or '', predicate, 'reviewed')
    c.cond_id = cond_id
    bw = R.words(behaviour)
    c.behaviour_verb = R.verb_lemma(bw[0]) if bw else ''
    c.behaviour_object = ' '.join(bw[1:])
    return c


# ---------------------------------------------------------------------------
# 2. Evidence and graded scoring
# ---------------------------------------------------------------------------

def comparators(text):
    found = {canon for sym, canon in SYMBOLS if sym in str(text)}
    found |= {COMPARATOR[w] for w in R.words(text) if w in COMPARATOR}
    return found


def evidence_units(g):
    """One unit per decision (condition + outgoing guard labels) and per action."""
    succ = {i: [] for i in range(g.n)}
    for u, v, lab in g.edges:
        succ[u].append((v, lab))
    units = []
    for i, (t, label) in enumerate(zip(g.types, g.labels)):
        if t == 'decision':
            guards = ' '.join(lab for _, lab in succ[i] if lab)
            text = f'{label} {guards}'.strip()
            alternative = len({v for v, _ in succ[i]}) >= 2
            units.append(dict(node=i, type=t, label=label, text=text, alternative=alternative))
        elif t == 'action':
            units.append(dict(node=i, type=t, label=label, text=label, alternative=False))
    return units, succ


def predicate_score(cond, unit):
    """Weighted share of the condition's content words found in the unit (exact 1,
    WordNet synonym / shared derivation / comparator 0.8); numbers weigh double and must
    appear literally."""
    w = R.words(unit['text'])
    normed = {R.norm(x) for x in w if x not in R.STOP}
    syn = set().union(*[R.noun_synonyms(x) for x in w]) if w else set()
    derived = set().union(*[R.word_verbs(x) for x in w]) if w else set()
    comps = comparators(unit['text'])
    items = [(x, 1.0) for x in cond.words] + [(n, 2.0) for n in cond.numbers]
    total = sum(wt for _, wt in items)
    if not total:
        return 0.0
    got = 0.0
    for word, wt in items:
        if word.isdigit():
            got += wt if word in w else 0.0
        elif word in normed:
            got += wt
        elif word in syn or (normed & R.noun_synonyms(word)) or (R.word_verbs(word) & derived) or \
                (COMPARATOR.get(word) and COMPARATOR[word] in comps):
            got += 0.8 * wt
    return got / total


def reach(succ, seeds, exclude=()):
    seen, q = set(seeds), deque(seeds)
    while q:
        for v, _ in succ[q.popleft()]:
            if v not in seen and v not in exclude:
                seen.add(v)
                q.append(v)
    return seen


def behaviour_nodes(cond, g, tau):
    if not cond.behaviour_verb and not cond.behaviour_object:
        return None
    req = R.requirement_from_text('B', 'goal', cond.behaviour_verb, cond.behaviour_object, 'behaviour')
    cands = [c for c in R.candidates(g, include_decisions=False)]
    return {c['node'] for c in cands if R.score(req, c)[0] >= tau}


def score_condition(cond, g, units, succ, tau=0.5, tau_beh=0.5):
    """Return dict(level, evidence node, predicate score, flags)."""
    best = max(units, key=lambda u: (predicate_score(cond, u), u['type'] == 'decision'), default=None)
    res = dict(level=0, l1=0, l2=0, l3=np.nan, pred_score=0.0, evidence_node=None, evidence_label='',
               behaviour_found=np.nan)
    if best is None:
        return res
    ps = predicate_score(cond, best)
    res.update(pred_score=ps, evidence_node=best['node'], evidence_label=best['text'])
    if ps < tau:
        return res
    res.update(level=1, l1=1)
    matched = [u for u in units if predicate_score(cond, u) >= tau]
    beh = behaviour_nodes(cond, g, tau_beh)
    res['behaviour_found'] = np.nan if beh is None else float(bool(beh))
    if cond.kind == 'temporal':
        # L2: event node and behaviour on a common path (either order); L3: correct order
        # (before -> behaviour precedes the event; after/upon -> event precedes the behaviour;
        # during/until -> either order).
        if not beh:
            res['l3'] = 0.0 if beh is not None else np.nan
            return res
        connected = correct = False
        for u in matched:
            down = reach(succ, [u['node']])
            for b in beh:
                fwd, bwd = b in down, u['node'] in reach(succ, [b])
                connected |= fwd or bwd
                correct |= (bwd if cond.marker == 'before' else fwd if cond.marker in ('after', 'upon') else fwd or bwd)
        if correct:
            res.update(level=3, l2=1, l3=1.0)
        elif connected:
            res.update(level=2, l2=1, l3=0.0)
        else:
            res['l3'] = 0.0
        return res
    decisions = [u for u in matched if u['type'] == 'decision' and u['alternative']]
    if not decisions:
        # Event trigger ("notify users WHEN a book becomes available"): for when/whenever/once
        # an event node that precedes the requested behaviour is a valid control representation.
        if cond.marker in TRIGGER and beh:
            for u in matched:
                if beh & reach(succ, [u['node']], exclude=set()) - {u['node']}:
                    res.update(level=3, l2=1, l3=1.0, evidence_node=u['node'], evidence_label=u['text'])
                    return res
        res['l3'] = 0.0 if beh is not None else np.nan
        return res
    res.update(level=2, l2=1, evidence_node=decisions[0]['node'], evidence_label=decisions[0]['text'])
    if beh is None:
        return res
    for u in decisions:
        d = u['node']
        branch_sets = [reach(succ, [v], exclude={d}) | {v} for v in {v for v, _ in succ[d]}]
        for b in beh:
            inside = [b in s for s in branch_sets]
            if any(inside) and not all(inside):             # behaviour is branch-specific
                res.update(level=3, l3=1.0, evidence_node=d, evidence_label=u['text'])
                return res
    res['l3'] = 0.0
    return res


# ---------------------------------------------------------------------------
# 3. Inventory review and human annotation
# ---------------------------------------------------------------------------

YES = {'y', 'yes', '1', 'true', 'keep'}
NO = {'n', 'no', '0', 'false', 'drop'}


def write_inventory_sheet(inventory, stories, path, extra_rows=1):
    rows = []
    for sid, story in stories.items():
        for c in inventory.get(sid, []):
            rows.append(dict(story_id=sid, story=story, cond_id=c.cond_id, kind=c.kind, marker=c.marker,
                             predicate=c.predicate, behaviour=f'{c.behaviour_verb} {c.behaviour_object}'.strip(),
                             negative='Y' if c.negative else 'N', keep='', corrected_kind='',
                             corrected_predicate='', corrected_behaviour=''))
        for k in range(extra_rows):
            rows.append(dict(story_id=sid, story=story, cond_id=f'NEW{k + 1}', kind='', marker='', predicate='',
                             behaviour='', negative='', keep='', corrected_kind='', corrected_predicate='',
                             corrected_behaviour=''))
    pd.DataFrame(rows).to_csv(path, index=False, encoding='utf-8-sig')


def read_inventory_review(path, inventory, stories):
    rev = pd.read_csv(path, dtype=str).fillna('')
    out, kept, dropped, added, reviewed = {}, 0, 0, 0, set()
    for sid in stories:
        sub = rev[rev.story_id == sid]
        auto = inventory.get(sid, [])
        decided = sub[sub.keep.str.strip().str.lower().isin(YES | NO) |
                      (sub.cond_id.str.startswith('NEW') & (sub.corrected_predicate.str.strip() != ''))]
        if decided.empty:
            out[sid] = auto
            continue
        reviewed.add(sid)
        new = []
        for c in auto:
            row = sub[sub.cond_id == c.cond_id]
            dec = row.keep.iloc[0].strip().lower() if len(row) else ''
            if dec in NO:
                dropped += 1
                continue
            kept += 1
            if len(row) and (row.corrected_predicate.iloc[0] or row.corrected_kind.iloc[0] or row.corrected_behaviour.iloc[0]):
                new.append(condition_from_text(c.cond_id, row.corrected_kind.iloc[0] or c.kind,
                                               row.corrected_predicate.iloc[0] or c.predicate,
                                               row.corrected_behaviour.iloc[0] or f'{c.behaviour_verb} {c.behaviour_object}',
                                               c.marker))
            else:
                new.append(c)
        for _, row in sub[sub.cond_id.str.startswith('NEW')].iterrows():
            if row.corrected_predicate.strip():
                added += 1
                new.append(condition_from_text(row.cond_id, row.corrected_kind.strip() or 'conditional',
                                               row.corrected_predicate, row.corrected_behaviour))
        out[sid] = new
    return out, dict(reviewed_stories=len(reviewed), auto_kept=kept, auto_dropped=dropped, added=added,
                     precision=kept / (kept + dropped) if kept + dropped else np.nan,
                     recall=kept / (kept + added) if kept + added else np.nan)


def diagram_listing(g):
    nodes = [f'n{i} {t}' + (f': {l}' if l else '') for i, (t, l) in enumerate(zip(g.types, g.labels))]
    edges = [f'n{u}->n{v}' + (f' [{l}]' if l else '') for u, v, l in g.edges]
    return '\n'.join(nodes), '; '.join(edges)


def write_annotation_sample(items, out, n, seed, double_share=0.3):
    df = pd.DataFrame(items)
    groups = list(df.groupby(['model', 'level'], observed=True))
    per = max(1, n // max(1, len(groups)))
    sample = pd.concat([g.sample(min(per, len(g)), random_state=seed) for _, g in groups])
    sample = sample.sample(frac=1, random_state=seed).reset_index(drop=True)          # shuffle, blind
    sample['item_id'] = [f'K{i + 1:04d}' for i in range(len(sample))]
    rng = np.random.default_rng(seed)
    sample['double_code'] = np.where(rng.random(len(sample)) < double_share, 'Y', '')
    sheet = sample[['item_id', 'double_code', 'story', 'condition', 'condition_kind', 'behaviour', 'nodes', 'edges']].copy()
    for col in ('human_level', 'polarity_correct', 'evidence_nodes', 'coder', 'notes'):
        sheet[col] = ''
    sheet.to_csv(out / 'annotation_sheet.csv', index=False, encoding='utf-8-sig')
    sample[['item_id', 'model', 'temperature', 'run', 'story_id', 'cond_id', 'level', 'pred_score']].to_csv(
        out / 'annotation_key.csv', index=False)


def weighted_kappa(a, b, k=4):
    a, b = np.asarray(a, int), np.asarray(b, int)
    O = np.zeros((k, k))
    for x, y in zip(a, b):
        O[x, y] += 1
    W = np.array([[(i - j) ** 2 for j in range(k)] for i in range(k)], float) / (k - 1) ** 2
    E = np.outer(O.sum(1), O.sum(0)) / O.sum()
    return float(1 - (W * O).sum() / (W * E).sum()) if (W * E).sum() > 0 else np.nan


def kappa(a, b):
    a, b = np.asarray(a, bool), np.asarray(b, bool)
    po = np.mean(a == b)
    pe = a.mean() * b.mean() + (1 - a.mean()) * (1 - b.mean())
    return float((po - pe) / (1 - pe)) if pe < 1 else np.nan


def read_coder(path):
    df = pd.read_csv(path, dtype=str).fillna('')
    df = df[df.human_level.str.strip().isin(['0', '1', '2', '3'])].copy()
    df['human_level'] = df.human_level.astype(int)
    return df[['item_id', 'human_level', 'polarity_correct']]


def validate(annotation_paths, key_path, seed, n_boot=2000):
    key = pd.read_csv(key_path)
    coders = [read_coder(p) for p in annotation_paths]
    out = dict(n_coders=len(coders))
    rows = []
    if len(coders) == 2:
        both = coders[0].merge(coders[1], on='item_id', suffixes=('_a', '_b'))
        out['inter_coder_items'] = len(both)
        if len(both) >= 10:
            rows.append(dict(comparison='coder A vs coder B', n=len(both),
                             weighted_kappa=weighted_kappa(both.human_level_a, both.human_level_b),
                             exact_agreement=float((both.human_level_a == both.human_level_b).mean()),
                             **{f'kappa_L>={k}': kappa(both.human_level_a >= k, both.human_level_b >= k) for k in (1, 2, 3)}))
        ref = coders[0].merge(coders[1][['item_id', 'human_level']].rename(columns={'human_level': 'b'}), on='item_id', how='left')
        ref = ref[ref.b.isna() | (ref.b == ref.human_level)]                  # consensus where double-coded
        out['disagreements'] = int(len(both) - (both.human_level_a == both.human_level_b).sum())
    else:
        ref = coders[0]
    m = key.merge(ref[['item_id', 'human_level']], on='item_id')
    out['validation_items'] = len(m)
    if len(m) >= 20:
        rng = np.random.default_rng(seed)
        boots = []
        for _ in range(n_boot):
            i = rng.integers(0, len(m), len(m))
            boots.append(weighted_kappa(m.level.to_numpy()[i], m.human_level.to_numpy()[i]))
        rows.append(dict(comparison='automatic vs human', n=len(m),
                         weighted_kappa=weighted_kappa(m.level, m.human_level),
                         weighted_kappa_ci=f'[{np.nanpercentile(boots, 2.5):.3f}, {np.nanpercentile(boots, 97.5):.3f}]',
                         exact_agreement=float((m.level == m.human_level).mean()),
                         **{f'kappa_L>={k}': kappa(m.level >= k, m.human_level >= k) for k in (1, 2, 3)},
                         auto_L2_rate=float((m.level >= 2).mean()), human_L2_rate=float((m.human_level >= 2).mean())))
        per_model = m.assign(diff=(m.level >= 2).astype(int) - (m.human_level >= 2).astype(int)).groupby('model')['diff'].mean()
        out['bias_by_model'] = per_model.round(3).to_dict()
    return pd.DataFrame(rows), out


# ---------------------------------------------------------------------------
# 4. Report
# ---------------------------------------------------------------------------

def make_figure(desc, models, outdir):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    outdir.mkdir(exist_ok=True)
    sub = desc[(desc.metric == 'ccov') & (desc.temperature != 'all')]
    fig, ax = plt.subplots(figsize=(8, 4.2))
    w = 0.8 / len(R.G.TEMPS)
    for j, t in enumerate(R.G.TEMPS):
        s = sub[sub.temperature == t].set_index('model').reindex(models)
        x = np.arange(len(models)) + (j - 1) * w
        ax.bar(x, s['mean'], w, yerr=np.vstack([s['mean'] - s.ci_low, s.ci_high - s['mean']]), capsize=3, label=t)
    ax.set_xticks(np.arange(len(models)), models)
    ax.set_ylim(0, 1.15)
    ax.set_ylabel('Mean (95% story-cluster CI)')
    ax.set_title('Condition coverage: share of conditions represented as control flow (L2+)')
    ax.legend(frameon=False, ncol=3, loc='upper center')
    fig.tight_layout()
    fig.savefig(outdir / 'fig1_ccov.png', dpi=150)
    plt.close(fig)
    return ['fig1_ccov.png']


def build_report(c):
    md, ci = R.G.md_table, R.G.ci_cell
    desc, models = c['desc'], c['models']
    L = ['# Condition Coverage (CCov) analysis', '',
         f'Generated by `ccov_analysis.py` ({VERSION}) with the shared parser of `ged_analysis.py` and the label model '
         'of `rac_analysis.py`. Inputs: ' + ', '.join(f'{m} = `{p.name}`' for m, p in c['books']) + '.', '']
    if c['status']:
        L += ['> **Validation status:** ' + c['status'], '']
    L += ['## 1. Condition inventory', '', md(c['inv_summary']), '', 'Conditions (first 40; full list in '
          '`conditions_automatic.csv`):', '', md(c['inv_list'].head(40)), '']
    if c.get('inv_metrics'):
        m = c['inv_metrics']
        L += [f"Inventory review: {m['reviewed_stories']} stories reviewed; extraction precision {m['precision']:.3f}, "
              f"recall {m['recall']:.3f} ({m['auto_kept']} kept, {m['auto_dropped']} dropped, {m['added']} added). "
              'Scoring uses the reviewed inventory.', '']
    L += ['## 2. Validity of the automatic levels', '']
    if c.get('val_table') is not None and len(c['val_table']):
        L += [md(c['val_table']), '']
        info = c['val_info']
        if 'bias_by_model' in info:
            L += ['Mean (automatic L2+ − human L2+) by model, a check that automatic errors do not favour particular '
                  'models: ' + ', '.join(f'{k} {v:+.3f}' for k, v in info['bias_by_model'].items()) + '.', '']
    else:
        L += ['No human annotations were supplied, so the accuracy of the automatic levels is unknown. '
              '`annotation_sheet.csv` is a blinded, shuffled sample stratified by model and automatic level; follow '
              '`CODEBOOK.md`, have a second coder code the rows with double_code = Y, and rerun with '
              '`--annotations coder1.csv coder2.csv`.', '']
    L += ['## 3. Chance baseline', '', 'Diagrams scored against another story\'s conditions (same model and '
          'temperature).', '', md(c['baselines']), '']
    L += ['## 4. Results', '', 'Eligible stories only (stories with at least one condition). Means with 95% '
          'story-cluster bootstrap CIs. CCov = share of conditions at L2 or higher (primary); L1 = predicate '
          'represented; L3 = controls the requested behaviour; graded = mean level / 3.', '']
    rows = []
    for (m, t), _ in c['diagrams'].groupby(['model', 'temperature'], sort=False):
        row = dict(model=m, temperature=t)
        for metric, name in (('ccov', 'CCov (L2+)'), ('l1_rate', 'L1+'), ('l3_rate', 'L3'), ('graded', 'Graded')):
            r = desc[(desc.metric == metric) & (desc.model == m) & (desc.temperature == t)].iloc[0]
            row[name] = ci(r)
        rows.append(row)
    rt = pd.DataFrame(rows)
    rt['model'] = pd.Categorical(rt.model, models)
    L += [md(rt.sort_values(['model', 'temperature'])), '']
    t = pd.DataFrame({'model': models})
    for metric, name in (('ccov', 'CCov (L2+)'), ('l1_rate', 'L1+'), ('l3_rate', 'L3'), ('graded', 'Graded'),
                         ('cc_ccov', 'Chance-corrected CCov')):
        s = desc[(desc.metric == metric) & (desc.temperature == 'all')].set_index('model').reindex(models)
        t[name] = [ci(r) for _, r in s.iterrows()]
    L += ['Pooled over temperatures:', '', md(t), '', 'Condition-level rates by kind (pooled):', '', md(c['by_kind']), '']
    L += ['## 5. Hypothesis tests', '', 'Matched tests on story-level means (eligible stories); Holm within family; '
          'Kendall\'s W and matched rank-biserial r.', '']
    om = c['omni']
    L += [md(om[[x for x in ['family', 'metric', 'context', 'n_stories', 'chi2', 'df', 'p', 'p_holm', 'kendalls_W'] if x in om]]), '']
    pw = c['pairwise']
    sig = pw[(pw.p_holm < 0.05) & (pw.family == 'models_pooled_over_temperature') & (pw.metric == 'ccov')]
    L += [f"{int((pw.p_holm < 0.05).sum())} of {len(pw)} pairwise comparisons significant after Holm. Pooled model "
          "comparisons on CCov:", '',
          md(sig[['comparison', 'mean_a', 'mean_b', 'mean_diff', 'rank_biserial', 'p_holm']]) if len(sig) else 'None significant.', '']
    g = c['gee_tests']
    L += ['GEE linear-probability/linear models (story clusters, exchangeable, robust SEs, sum-to-zero coding); '
          'size-adjusted models add log(number of nodes).', '',
          md(g[[x for x in ['analysis', 'outcome', 'size_adjusted', 'term', 'chi2', 'df', 'p', 'status'] if x in g]]), '']
    L += ['## 6. Sensitivity analyses', '', md(c['sensitivity']), '']
    L += ['## Limitations', '',
          f"- Only {c['n_eligible']} of {c['n_stories']} stories state a condition; precision is limited and most diagrams have one condition, so CCov is close to binary per diagram (graded score reported).",
          '- Conditions and their link to the requested behaviour are extracted automatically; without the inventory review their precision and recall are unknown.',
          '- Predicate matching is lexical-semantic; paraphrases without related words are missed (e.g. "during the semester" vs "within drop period?"). Polarity is judged only by human coders.',
          '- Guards are not evaluated; "branch-specific" behaviour is structural.', '']
    if c.get('figures'):
        L += ['## Figures', ''] + [f'![{f}](figures/{f})' for f in c['figures']] + ['']
    return '\n'.join(L)


CODEBOOK = r"""# CCov coding manual

You judge one condition of a user story against one diagram, shown as numbered nodes (n0, n1, ...) with their
types and labels, and the edges between them with their guard labels. The model that produced the diagram is
hidden; items are shuffled. Code `human_level` (0-3), `polarity_correct` (Y/N/NA) and the node ids you relied
on (`evidence_nodes`, e.g. "n4 n7"); enter your initials in `coder`.

## Levels
- **0 - not represented.** No node or guard expresses the condition's predicate.
- **1 - predicate represented.** Some node or guard expresses the predicate (same meaning; wording, synonyms,
  symbols such as ">" for "exceeds" and the opposite polarity are acceptable), but it does not control the flow
  as required for level 2.
- **2 - represented as control flow.**
  - Conditional (if/when/unless/once) and quantitative (up to N, beyond, exceed ...) conditions: a decision
    (if/elseif/switch/while/repeat condition) tests the predicate and has an alternative path. For when/once an
    event node that triggers the requested behaviour also counts.
  - Temporal conditions (before/after/upon/during/until): the event and the requested behaviour are on a common
    path.
- **3 - controls the requested behaviour.** Conditional/quantitative: the requested behaviour lies on the branch
  the condition selects (not on every path), or follows the triggering event. Temporal: the order is correct
  (before: behaviour precedes the event; after/upon: follows it; during/until: within or bounded by it).
A higher level implies the lower ones. If the predicate appears only with the wrong meaning, code 0.

## Polarity
`polarity_correct` = Y if the behaviour is on the branch where the predicate holds as the story requires
(e.g. "unless payment is made" -> restriction on the "not paid" branch), N if on the opposite branch, NA for
levels 0-1 or temporal conditions.

## Examples
- Story "notify users when a reserved book becomes available"; diagram: decision "Book available?" -[yes]->
  "Send notification", -[no]-> "Wait" => level 3, polarity Y.
- Same story; diagram has only an action "Check book availability" followed by "Send notification" on every path
  => level 1.
- Story "invite up to 15 estimators"; decision "Invitees < 15?" with an alternative path, "Send invitation" on
  the yes branch => level 3 ("< 15" expresses the bound).
- Story "approve ads before publication"; "Approve ad" precedes "Publish ad" => level 3; "Publish ad" precedes
  "Approve ad" => level 2.

## Procedure
Code independently; do not discuss items before both coders finish. A second coder codes the rows with
`double_code = Y` (save as a separate file). Disagreements are reported; for validation only agreed items and
single-coded items are used.
"""


METHODOLOGY = r"""# CCov methodology

## Inventory
Goal clause ("I want / need / would like ..." up to "so that"). Conditions: adverbial clauses introduced by
if/when/whenever/unless/once/until/as soon as (spaCy dependency parse; coordinated verb phrases that are new
requested actions are excluded), temporal/constraint prepositional phrases (before/after/upon/during/until/
beyond/unless; pattern based), quantitative bounds (up to N, more/less than N, at least/most N, maximum/minimum
N, exceed ...). Each condition is linked to the requested behaviour of the verb it modifies (RAC requirement, or
that verb with its object). Polarity is negative for "unless" and explicit negation. Stories without conditions
are not eligible. Rationale ("so that") clauses are ignored.

## Automatic levels
Evidence units: each decision (condition label plus outgoing guard labels; "alternative" = at least two distinct
successors) and each action. Predicate score = weighted share of the condition's content words found in a unit:
exact WordNet-normalised word 1, WordNet noun synonym / shared derivation / comparator word-symbol match (exceed
~ ">", up to ~ "<=") 0.8; numbers weigh double and must appear literally. Represented if score >= 0.5.
L1: some unit represents the predicate. L2/L3 as in CODEBOOK.md: decision with alternative (L2) and requested
behaviour (RAC matching, score >= 0.5) only on some branches of that decision (L3); for when/whenever/once an
event node from which the behaviour is reachable gives L3; temporal: event and behaviour on a common path (L2) in
the correct order (L3).

## Outcomes
Diagram level (eligible stories): CCov = share of conditions with level >= 2 (primary); L1+ rate; L3 rate
(conditions with an identifiable behaviour); graded = mean level / 3; chance-corrected CCov = (CCov - b)/(1 - b),
b = mean CCov of different-story pairs. Diagrams without a graph score 0 (primary) or are excluded
(sensitivity). Condition-level rates by kind are reported descriptively.

## Validation
Inventory review sheet (keep / correct / add, as in RAC) -> extraction precision and recall. Annotation sheet:
blinded, shuffled, stratified by model x automatic level; 30% flagged for double coding. Reported: inter-coder
quadratic weighted kappa on levels and Cohen's kappa for L>=1, L>=2, L>=3; agreement of automatic levels with the
human consensus (weighted kappa with bootstrap CI, per-level kappa, automatic vs human L2+ rates) and the
automatic-minus-human difference by model (differential error check).

## Inference
Story-cluster percentile bootstrap CIs; matched Friedman / Wilcoxon (Pratt) on story-level means in three families,
Holm within family, Kendall's W and matched rank-biserial r; GEE (Gaussian, identity, exchangeable, robust SEs,
story clusters, sum-to-zero coding) with and without log(nodes). Sensitivity: predicate threshold 0.4 / 0.6,
failures excluded, L1 and L3 outcomes, conditional/quantitative only.
"""


# ---------------------------------------------------------------------------
# 5. Self-test
# ---------------------------------------------------------------------------

def self_test():
    def conds(story):
        return [(c.kind, c.marker, c.words, c.numbers, c.negative, c.behaviour_verb) for c in story_conditions(story)[0]]
    c = conds('As an admin, I want to notify users when a reserved book becomes available, so that x.')
    assert c and c[0][0] == 'conditional' and 'book' in c[0][2] and c[0][5] == 'notify'
    c = conds('As a dev, I want to notify players when servers are full and place them in a queue, so that x.')
    assert c[0][2] == ('server', 'full')                                  # coordinated action excluded
    c = conds('As a user, I want to restrict access to paid content unless payment is made, so that x.')
    assert c[0][4] is True
    c = conds('As a manager, I want to invite up to 15 estimators, so that x.')
    assert c[0][0] == 'quantitative' and c[0][3] == ('15',)
    c = conds('As an admin, I want to approve help-wanted ads before publication, so that x.')
    assert c[0][:2] == ('temporal', 'before')
    assert conds('As a user, I want to reserve a book, so that I can read it when I want.') == []

    def score(story, body):
        cond = story_conditions(story)[0][0]
        g = R.G.parse_diagram('@startuml\nstart\n' + body + '\nstop\n@enduml')[0]
        units, succ = evidence_units(g)
        return score_condition(cond, g, units, succ)['level']
    st = 'As an admin, I want to notify users when a reserved book becomes available, so that x.'
    assert score(st, 'if (Reserved book available?) then (yes)\n:Notify user;\nelse (no)\n:Wait;\nendif') == 3
    assert score(st, 'if (Reserved book available?) then (yes)\n:Wait;\nelse (no)\n:Wait more;\nendif\n:Archive;') == 2
    assert score(st, ':Check reserved book availability;\n:Archive record;') == 1
    assert score(st, ':Open dashboard;') == 0
    assert score(st, ':Reserved book becomes available;\n:Notify user;') == 3        # event trigger
    q = 'As a manager, I want to invite up to 15 estimators, so that x.'
    assert score(q, 'if (Estimators < 15?) then (yes)\n:Invite estimator;\nelse (no)\n:Show limit;\nendif') == 3
    t = 'As an admin, I want to approve help-wanted ads before publication, so that x.'
    assert score(t, ':Approve help-wanted ad;\n:Publication of ad;') == 3
    assert score(t, ':Publication of ad;\n:Approve help-wanted ad;') == 2
    assert weighted_kappa([0, 1, 2, 3], [0, 1, 2, 3]) == 1.0
    assert kappa([1, 1, 0, 0], [1, 1, 0, 0]) == 1.0
    print('Self-tests passed')


# ---------------------------------------------------------------------------
# 6. Main pipeline
# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--input', action='append', help='MODEL=WORKBOOK (repeat)')
    here = Path(__file__).resolve().parent
    ap.add_argument('--rac-module', default=str(here / 'rac_analysis.py'))
    ap.add_argument('--ged-module', default=str(here / 'ged_analysis.py'))
    ap.add_argument('--sheet', default='auto')
    ap.add_argument('--output', default='ccov_results')
    ap.add_argument('--tau', type=float, default=0.5)
    ap.add_argument('--baseline-pairs', type=int, default=300)
    ap.add_argument('--annotation-sample', type=int, default=300)
    ap.add_argument('--inventory-review')
    ap.add_argument('--annotations', nargs='+', help='One or two filled annotation sheets (coder A [coder B])')
    ap.add_argument('--annotation-key', help='annotation_key.csv (default: next to the first annotation file)')
    ap.add_argument('--bootstrap', type=int, default=2000)
    ap.add_argument('--seed', type=int, default=2026)
    ap.add_argument('--no-figures', action='store_true')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    rac_path, ged_path = load_modules(args.rac_module, args.ged_module)
    if args.self_test:
        self_test()
        return
    if not args.input:
        ap.error('Supply at least one --input MODEL=WORKBOOK')
    if args.annotations and len(args.annotations) > 2:
        ap.error('--annotations takes one or two files')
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
    G, TEMPS, tau = R.G, R.G.TEMPS, args.tau

    d = G.load_book(books[0][1], books[0][0], args.sheet)
    d = pd.concat([d] + [G.load_book(p, m, args.sheet) for m, p in books[1:]], ignore_index=True)
    if any(set(d[d.model == m].story_id) != set(d[d.model == models[0]].story_id) for m in models):
        raise ValueError('Workbooks contain different story sets')
    stories = dict(d.drop_duplicates('story_id')[['story_id', 'story']].itertuples(index=False))

    # -- inventory ------------------------------------------------------------------------
    inventory = {sid: story_conditions(st)[0] for sid, st in stories.items()}
    write_inventory_sheet(inventory, stories, out / 'inventory_review_sheet.csv')
    inv_rows = lambda inv: pd.DataFrame([dict(story_id=sid, story=stories[sid], **{k: (', '.join(v) if isinstance(v, tuple) else v)
                                             for k, v in asdict(c).items()}) for sid, cs in inv.items() for c in cs])
    inv_rows(inventory).to_csv(out / 'conditions_automatic.csv', index=False)
    inv_metrics = None
    if args.inventory_review:
        inventory, inv_metrics = read_inventory_review(args.inventory_review, inventory, stories)
        inv_rows(inventory).to_csv(out / 'conditions_reviewed.csv', index=False)
    eligible = {sid for sid, cs in inventory.items() if cs}

    # -- scoring --------------------------------------------------------------------------------
    print(f'Scoring {len(eligible)} eligible stories ...', flush=True)
    graphs, rows, crow, items = {}, [], [], []
    for r in d.itertuples():
        g, err, _, _ = G.parse_diagram(r.source)
        graphs[(r.model, r.story_id, r.temperature, r.run)] = g
        if r.story_id not in eligible:
            continue
        conds = inventory[r.story_id]
        rec = dict(model=r.model, story_id=r.story_id, temperature=r.temperature, run=r.run, excel_row=r.excel_row,
                   n_conditions=len(conds), failure=g is None, failure_reason=err, n_nodes=g.n if g else np.nan)
        if g is None:
            rows.append(rec)
            continue
        units, succ = evidence_units(g)
        res = {t_: [score_condition(c, g, units, succ, t_) for c in conds] for t_ in sorted({tau, 0.4, 0.6})}
        main_res = res[tau]
        lv = np.array([x['level'] for x in main_res])
        l3 = np.array([x['l3'] for x in main_res], float)
        cond_kinds = np.array([c.kind for c in conds])
        rec.update(ccov=float(np.mean(lv >= 2)), l1_rate=float(np.mean(lv >= 1)),
                   l3_rate=float(np.nanmean(l3)) if np.isfinite(l3).any() else np.nan, graded=float(lv.mean() / 3),
                   ccov_tau_0_4=float(np.mean([x['level'] >= 2 for x in res[0.4]])),
                   ccov_tau_0_6=float(np.mean([x['level'] >= 2 for x in res[0.6]])),
                   ccov_decision_kinds=float(np.mean(lv[cond_kinds != 'temporal'] >= 2)) if (cond_kinds != 'temporal').any() else np.nan)
        nodes, edges = diagram_listing(g)
        for c, x in zip(conds, main_res):
            crow.append(dict(model=r.model, story_id=r.story_id, temperature=r.temperature, run=r.run, cond_id=c.cond_id,
                             kind=c.kind, marker=c.marker, predicate=c.predicate, level=x['level'],
                             pred_score=x['pred_score'], l3=x['l3'], evidence_node=x['evidence_node'],
                             evidence_label=x['evidence_label']))
            items.append(dict(model=r.model, temperature=r.temperature, run=r.run, story_id=r.story_id, story=r.story,
                              cond_id=c.cond_id, condition=f'{c.marker.upper()} {c.predicate}', condition_kind=c.kind,
                              behaviour=f'{c.behaviour_verb} {c.behaviour_object}'.strip(), nodes=nodes, edges=edges,
                              level=x['level'], pred_score=x['pred_score']))
        rows.append(rec)
    dg = pd.DataFrame(rows)
    outcome_cols = ['ccov', 'l1_rate', 'graded', 'ccov_tau_0_4', 'ccov_tau_0_6', 'ccov_decision_kinds', 'l3_rate']
    for col in outcome_cols:
        if col not in dg:
            dg[col] = np.nan
    dg['ccov_sens'] = dg.ccov.where(~dg.failure)
    for col in ('ccov', 'l1_rate', 'graded', 'ccov_tau_0_4', 'ccov_tau_0_6'):
        dg[col] = dg[col].where(~dg.failure, 0.0)
    dg['denom'] = dg.n_nodes.fillna(dg.n_nodes.median())
    conds_df = pd.DataFrame(crow)
    conds_df.to_csv(out / 'condition_levels.csv', index=False)
    write_annotation_sample(items, out, args.annotation_sample, args.seed)
    (out / 'CODEBOOK.md').write_text(CODEBOOK, encoding='utf-8')

    # -- chance baseline ------------------------------------------------------------------------
    elig = sorted(eligible)
    allst = sorted(stories)
    base_pairs = set()
    while len(base_pairs) < min(args.baseline_pairs, len(elig) * (len(allst) - 1)):
        b = elig[rng.integers(len(elig))]
        a = allst[rng.integers(len(allst))]
        if a != b:
            base_pairs.add((a, b))
    brows = []
    for m in models:
        for t in TEMPS:
            for a, b in sorted(base_pairs):
                g = graphs[(m, a, t, 1)]
                if g is None:
                    continue
                units, succ = evidence_units(g)
                lv = [score_condition(c, g, units, succ, tau)['level'] for c in inventory[b]]
                brows.append(dict(model=m, temperature=t, diagram_story=a, condition_story=b,
                                  ccov=float(np.mean(np.array(lv) >= 2)), l1_rate=float(np.mean(np.array(lv) >= 1))))
    base = pd.DataFrame(brows)
    baselines = base.groupby(['model', 'temperature'], sort=False).agg(
        n_pairs=('ccov', 'size'), baseline_ccov=('ccov', 'mean'), baseline_l1=('l1_rate', 'mean')).reset_index()
    baselines['auc_ccov'] = [G.auc(dg[(dg.model == r.model) & (dg.temperature == r.temperature) & ~dg.failure].graded,
                                   base[(base.model == r.model) & (base.temperature == r.temperature)].ccov)
                             for r in baselines.itertuples()]
    bl = baselines.set_index(['model', 'temperature']).baseline_ccov
    b = np.array([bl.get((r.model, r.temperature), np.nan) for r in dg.itertuples()])
    dg['cc_ccov'] = (dg.ccov - b) / (1 - b)

    # -- validation -------------------------------------------------------------------------------
    val_table, val_info, status = None, {}, []
    if args.annotations:
        key = args.annotation_key or str(Path(args.annotations[0]).resolve().parent / 'annotation_key.csv')
        val_table, val_info = validate(args.annotations, key, args.seed)
        val_table.to_csv(out / 'validation.csv', index=False)
        if len(args.annotations) < 2:
            status.append('only one coder: inter-coder reliability unknown')
        if val_info.get('validation_items', 0) < 20:
            status.append('fewer than 20 usable annotations')
    else:
        status.append('automatic levels have not been checked against human coding')
    if inv_metrics is None:
        status.append('the condition inventory has not been reviewed')
    elif inv_metrics['reviewed_stories'] < len(stories):
        status.append(f"the inventory was reviewed for {inv_metrics['reviewed_stories']} of {len(stories)} stories")
    status = ('UNVALIDATED: ' + '; '.join(status) + '. Absolute CCov levels should not be interpreted before '
              'the annotation sheets are completed (see CODEBOOK.md).') if status else ''

    # -- statistics -------------------------------------------------------------------------------
    story_index = {s: i for i, s in enumerate(elig)}
    W = rng.multinomial(len(elig), np.full(len(elig), 1 / len(elig)), size=args.bootstrap)
    metrics = outcome_cols + ['ccov_sens', 'cc_ccov']
    desc = pd.concat([G.cluster_bootstrap_means(dg, mt, ['model', 'temperature'], story_index, W) for mt in metrics] +
                     [G.cluster_bootstrap_means(dg, mt, ['model'], story_index, W).assign(temperature='all')
                      for mt in metrics], ignore_index=True)
    omni, pairwise = G.run_matched_tests(dg, models, ['ccov', 'graded', 'l1_rate'])
    gt = []
    for outcome, label in (('ccov', 'primary'), ('graded', 'secondary'), ('l3_rate', 'secondary'),
                           ('ccov_sens', 'sensitivity'), ('ccov_decision_kinds', 'sensitivity')):
        gt.append(G.gee_models(dg, outcome, label)[0])
    gee_tests = pd.concat(gt, ignore_index=True)
    sens = pd.DataFrame({'model': models})
    for col, name in (('ccov', f'Primary (τ={tau:g})'), ('ccov_tau_0_4', 'τ = 0.4'), ('ccov_tau_0_6', 'τ = 0.6'),
                      ('ccov_sens', 'Failures excluded'), ('ccov_decision_kinds', 'Conditional/quantitative only'),
                      ('l1_rate', 'L1+ (predicate only)'), ('l3_rate', 'L3 (controls behaviour)')):
        s = desc[(desc.metric == col) & (desc.temperature == 'all')].set_index('model').reindex(models)
        sens[name] = [G.ci_cell(r) for _, r in s.iterrows()]
    by_kind = (conds_df.assign(L1=conds_df.level >= 1, L2=conds_df.level >= 2, L3=conds_df.level >= 3)
               .groupby(['model', 'kind'])[['L1', 'L2', 'L3']].mean().round(3).reset_index())
    by_kind = by_kind.pivot(index='model', columns='kind', values='L2').reindex(models).reset_index()
    by_kind.columns = ['model'] + [f'L2+ {c}' for c in by_kind.columns[1:]]
    allc = [c for cs in inventory.values() for c in cs]
    inv_summary = pd.DataFrame([dict(stories=len(stories), eligible_stories=len(eligible), conditions=len(allc),
                                     conditional=sum(c.kind == 'conditional' for c in allc),
                                     temporal=sum(c.kind == 'temporal' for c in allc),
                                     quantitative=sum(c.kind == 'quantitative' for c in allc),
                                     negative_polarity=sum(c.negative for c in allc))])
    inv_list = pd.DataFrame([dict(kind=c.kind, marker=c.marker, predicate=c.predicate[:50],
                                  behaviour=f'{c.behaviour_verb} {c.behaviour_object}'.strip()[:40])
                             for cs in inventory.values() for c in cs])

    dg.to_csv(out / 'diagram_scores.csv', index=False)
    base.to_csv(out / 'baseline_pairs.csv', index=False)
    baselines.to_csv(out / 'baselines.csv', index=False)
    desc.to_csv(out / 'descriptives.csv', index=False)
    omni.to_csv(out / 'tests_omnibus.csv', index=False)
    pairwise.to_csv(out / 'tests_pairwise.csv', index=False)
    gee_tests.to_csv(out / 'gee_wald_tests.csv', index=False)
    sens.to_csv(out / 'sensitivity.csv', index=False)
    (out / 'methodology.md').write_text(METHODOLOGY, encoding='utf-8')
    figures = [] if args.no_figures else make_figure(desc, models, out / 'figures')
    report = build_report(dict(desc=desc, models=models, books=books, diagrams=dg, inv_summary=inv_summary,
                               inv_list=inv_list, inv_metrics=inv_metrics, val_table=val_table, val_info=val_info,
                               baselines=baselines, omni=omni, pairwise=pairwise, gee_tests=gee_tests,
                               sensitivity=sens, by_kind=by_kind, figures=figures, status=status,
                               n_eligible=len(eligible), n_stories=len(stories)))
    (out / 'report.md').write_text(report, encoding='utf-8')
    import scipy
    meta = dict(version=VERSION, script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                rac_module_sha256=hashlib.sha256(rac_path.read_bytes()).hexdigest(),
                ged_module_sha256=hashlib.sha256(ged_path.read_bytes()).hexdigest(),
                inputs=[dict(model=m, path=str(p.resolve()), sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for m, p in books],
                options=vars(args), validated=dict(inventory=inv_metrics is not None, annotations=bool(args.annotations)),
                versions=dict(python=platform.python_version(), numpy=np.__version__, pandas=pd.__version__, scipy=scipy.__version__))
    (out / 'run_metadata.json').write_text(json.dumps(meta, indent=2, default=str), encoding='utf-8')
    summary = desc[(desc.temperature == 'all') & desc.metric.isin(['ccov', 'graded', 'l1_rate', 'cc_ccov'])]
    print(summary.pivot(index='model', columns='metric', values='mean').reindex(models).round(3).to_string())
    if status:
        print(status)
    print(f'Report: {(out / "report.md").resolve()}')


if __name__ == '__main__':
    main()
