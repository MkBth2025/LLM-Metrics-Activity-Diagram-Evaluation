#!/usr/bin/env python3
"""Graph Edit Distance (GED) analysis of LLM-generated PlantUML activity diagrams.

For every model x story x temperature, the two generated runs are converted into
directed, attributed control-flow multigraphs and compared by graph edit distance.

What makes the distances defensible:
  * Upper bounds: every distance is the cost of an explicit edit path, found by
    multi-start IPFP (integer projected fixed point; Bougleux et al., 2017) on the
    quadratic-assignment formulation of GED, started from bipartite (BRANCH),
    sequence-alignment and random initialisations.
  * Lower bounds: BRANCH lower bound (Blumenthal & Gamper, 2018) and a
    label-multiset bound. Pairs whose bounds meet are certified optimal; for all
    others the true GED lies in [lower, upper], and the analysis is repeated on the
    lower bounds to show whether conclusions depend on approximation error.
  * Exact validation: optionally, exact GED is computed (NetworkX A*) for a
    stratified subsample to measure the approximation gap directly.
  * Chance correction: similarity is compared with a per-model x temperature
    baseline of diagrams for *different* stories, giving a chance-corrected
    similarity and a discrimination AUC.
  * Broad parser: all common PlantUML activity syntax (aliases, switch, repeat with
    inline actions, backward, all arrow styles, jumps, swimlanes, fences, prose).
    Unclosed structures are implicitly closed as PlantUML does; genuine lexical
    failures are treated as outcomes (worst case) in the primary analysis and
    excluded in a sensitivity analysis.

Statistics: story-clustered bootstrap CIs; matched Friedman / Wilcoxon tests with
Holm adjustment within pre-defined families and effect sizes; GEE (story clusters,
robust SEs) for model, temperature and model x temperature, with and without size
adjustment.

Install:   pip install numpy pandas scipy statsmodels matplotlib networkx openpyxl
Run:       python ged_analysis.py --input GPT=UserStories_Chatgpt.xlsx \\
               --input Claude=UserStories_Claude.xlsx ... [--validate-exact 150]
Self-test: python ged_analysis.py --self-test
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import time
import warnings
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import lru_cache
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats
from scipy.optimize import linear_sum_assignment

VERSION = 'GED-2.0'
TEMPS = ('T 0.0', 'T 0.5', 'T 1.0')
VARIANTS = ('struct', 'full', 'full_char')
TEXT_TYPES = ('action', 'decision', 'connector')
ACTION_END_CHARS = set(';|<>/\\]}')
BIG = 1e4


# ---------------------------------------------------------------------------
# 1. Label distances
# ---------------------------------------------------------------------------

STOPWORDS = set('''a an the of to for in on at by with and or is are be been being it its this that
these those as from into than then so if not no yes do does did has have had was were will would can
could should may might must shall user users system'''.split())


def normalize(text):
    text = str(text).replace('\\n', ' ')
    text = re.sub(r'<[^>]+>', ' ', text)            # creole/HTML markup
    text = re.sub(r'[*_~"`]+', ' ', text)
    return re.sub(r'\s+', ' ', text).strip().lower()


def stem(word):
    """Light, conservative suffix stripping: plural, -ied/-ies, -ing, -ed, final -e."""
    if len(word) > 4 and word.endswith(('ies', 'ied')):
        word = word[:-3] + 'y'
    elif len(word) > 3 and word.endswith('s') and not word.endswith(('ss', 'us', 'is')):
        word = word[:-1]
    for suffix in ('ing', 'ed'):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            word = word[:-len(suffix)]
            break
    if len(word) > 4 and word.endswith('e'):
        word = word[:-1]
    return word


@lru_cache(maxsize=500000)
def tokens(text):
    words = re.findall(r'[a-z0-9]+', normalize(text))
    return frozenset(stem(w) for w in words if w not in STOPWORDS)


@lru_cache(maxsize=500000)
def token_distance(a, b):
    """1 - Dice coefficient on stemmed content-word sets (lexical, not semantic)."""
    if normalize(a) == normalize(b):
        return 0.0
    ta, tb = tokens(a), tokens(b)
    if not ta and not tb:
        return 0.0 if not normalize(a) and not normalize(b) else 1.0
    return 1.0 - 2 * len(ta & tb) / (len(ta) + len(tb))


@lru_cache(maxsize=500000)
def char_distance(a, b):
    """Symmetric character distance (sensitivity analysis)."""
    a, b = normalize(a), normalize(b)
    if a == b:
        return 0.0
    return 1.0 - (SequenceMatcher(None, a, b, autojunk=False).ratio() +
                  SequenceMatcher(None, b, a, autojunk=False).ratio()) / 2


LABEL_DISTANCE = {'struct': None, 'full': token_distance, 'full_char': char_distance}


# ---------------------------------------------------------------------------
# 2. Graph representation
# ---------------------------------------------------------------------------

@dataclass
class Graph:
    types: list = field(default_factory=list)
    labels: list = field(default_factory=list)
    lanes: list = field(default_factory=list)
    edges: list = field(default_factory=list)        # (u, v, label); parallel edges allowed

    @property
    def n(self):
        return len(self.types)

    @property
    def m(self):
        return len(self.edges)

    def add(self, kind, label='', lane=''):
        self.types.append(kind)
        self.labels.append(normalize(label))
        self.lanes.append(lane)
        return self.n - 1

    def link(self, flows, dest):
        for u, label in flows:
            self.edges.append((u, dest, normalize(label)))

    def edge_groups(self):
        groups = defaultdict(list)
        for u, v, label in self.edges:
            groups[(u, v)].append(label)
        return groups

    def adjacency(self):
        A = np.zeros((self.n, self.n))
        for u, v, _ in self.edges:
            A[u, v] += 1
        return A

    def degrees(self):
        out, inc = np.zeros(self.n), np.zeros(self.n)
        for u, v, _ in self.edges:
            out[u] += 1
            inc[v] += 1
        return out, inc

    def to_json(self):
        return dict(types=self.types, labels=self.labels, lanes=self.lanes,
                    edges=[list(e) for e in self.edges])

    def to_dot(self, title=''):
        shape = dict(action='box', decision='diamond', merge='diamond', start='circle',
                     stop='doublecircle', terminate='octagon', fork='rect', join='rect',
                     loop_entry='diamond', connector='circle')
        out = [f'digraph G {{ label="{title[:80]}"; node [fontsize=10];']
        for i, (t, l) in enumerate(zip(self.types, self.labels)):
            text = (t if not l else f'{t}: {l}').replace('"', "'")[:60]
            out.append(f'  n{i} [shape={shape.get(t, "box")} label="{i} {text}"];')
        for u, v, l in self.edges:
            out.append(f'  n{u} -> n{v} [label="{l[:30]}"];')
        out.append('}')
        return '\n'.join(out)


# ---------------------------------------------------------------------------
# 3. PlantUML activity parser -> control-flow graph
# ---------------------------------------------------------------------------

class ParseError(Exception):
    pass


def extract_block(text):
    """Return (block body lines, notes). Raises ParseError if no single block."""
    if not isinstance(text, str) or not text.strip():
        raise ParseError('MISSING_DIAGRAM')
    lines = text.splitlines()
    starts = [i for i, l in enumerate(lines) if re.match(r'^\s*@startuml\b', l, re.I)]
    ends = [i for i, l in enumerate(lines) if re.match(r'^\s*@enduml\b', l, re.I)]
    if not starts:
        raise ParseError('NO_STARTUML')
    if len(starts) > 1:
        raise ParseError('MULTIPLE_UML_BLOCKS')
    after = [e for e in ends if e > starts[0]]
    if not after:
        raise ParseError('NO_ENDUML')
    s, e = starts[0], after[0]
    outside = [l.strip() for l in lines[:s] + lines[e + 1:] if l.strip()]
    notes = []
    if any(l.startswith('```') for l in outside):
        notes.append('MARKDOWN_FENCE')
    if any(not l.startswith('```') for l in outside):
        notes.append('PROSE_OUTSIDE_BLOCK')
    return lines[s + 1:e], notes


class GraphBuilder:
    """Builds the control-flow multigraph of one diagram.

    Node types: start, stop, terminate (kill/detach), action, decision, merge,
    loop_entry, fork, join, connector. Edge labels carry branch guards and arrow
    labels. Presentation (notes, titles, styles, colours) is ignored; swimlanes are
    recorded as a node attribute but do not enter the edit costs.
    """

    def __init__(self, lines):
        self.lines = lines
        self.i = 0
        self.g = Graph()
        self.front = []                 # dangling flows: (node, pending label)
        self.stack = []
        self.lane = ''
        self.connectors = {}
        self.warnings = []

    def warn(self, code):
        self.warnings.append(f'{code}:{self.i + 2}')

    def next_line(self):
        self.i += 1
        return self.lines[self.i] if self.i < len(self.lines) else None

    # -- lexical helpers ----------------------------------------------------------
    def read_parens(self, s):
        s = s.lstrip()
        if not s.startswith('('):
            raise ParseError(f'MISSING_PARENTHESES:{self.i + 2}')
        depth, quoted, buf = 0, False, []
        while True:
            for k, c in enumerate(s):
                if c == '"':
                    quoted = not quoted
                elif not quoted and c == '(':
                    depth += 1
                    if depth == 1:
                        continue
                elif not quoted and c == ')':
                    depth -= 1
                    if depth == 0:
                        return ''.join(buf).strip(), s[k + 1:].strip()
                buf.append(c)
            nxt = self.next_line()
            if nxt is None:
                raise ParseError(f'UNTERMINATED_CONDITION:{self.i + 1}')
            buf.append(' ')
            s = nxt

    def read_action(self, s):
        """s starts after ':'. Returns (label, rest of line after terminator)."""
        buf = []
        while True:
            p = 0
            while p < len(s):
                ent = re.match(r'&(?:#\d+|#x[0-9a-f]+|[a-z][a-z0-9]*);', s[p:], re.I)
                if ent:
                    buf.append(s[p:p + ent.end()])
                    p += ent.end()
                    continue
                if s[p] == ';':
                    return ' '.join(buf + [s[:p]]).strip(), s[p + 1:].strip()
                p += 1
            stripped = s.rstrip()
            if stripped and stripped[-1] in ACTION_END_CHARS:
                return (' '.join(buf) + ' ' + stripped[:-1]).strip(), ''
            buf.append(s)
            nxt = self.next_line()
            if nxt is None:
                raise ParseError(f'UNTERMINATED_ACTIVITY:{self.i + 1}')
            s = nxt

    def labels_after(self, s):
        """Parse 'then (l)', 'is (l)', 'equals (l)', 'not (l)' guard labels."""
        found = {}
        while True:
            m = re.match(r'^(then|is|equals|not)\b\s*', s, re.I)
            if not m:
                return found, s
            word = m.group(1).lower()
            s = s[m.end():]
            if s.startswith('('):
                found[word], s = self.read_parens(s)
            else:
                found.setdefault(word, '')

    def skip_block(self, pattern, code):
        while True:
            nxt = self.next_line()
            if nxt is None:
                raise ParseError(f'{code}:EOF')
            if re.match(pattern, nxt.strip(), re.I):
                return

    # -- graph helpers --------------------------------------------------------------
    def node(self, kind, label=''):
        v = self.g.add(kind, label, self.lane)
        self.g.link(self.front, v)
        return v

    def find(self, kinds):
        for j in range(len(self.stack) - 1, -1, -1):
            if self.stack[j]['kind'] in kinds:
                return j
        return None

    def unwind_to(self, j):
        while len(self.stack) - 1 > j:
            f = self.stack[-1]
            self.warn('IMPLICIT_CLOSE_' + f['kind'].upper())
            self.close_top()

    def close_top(self, label=''):
        f = self.stack.pop()
        k = f['kind']
        if k == 'if':
            ends = f['ends'] + self.front + ([] if f['has_else'] else [(f['last'], '')])
            self.merge(ends)
        elif k == 'switch':
            self.merge(f['ends'] + (self.front if f['cases'] else []) +
                       ([] if f['cases'] else [(f['decision'], '')]))
        elif k == 'while':
            self.g.link(self.front, f['decision'])
            self.front = [(f['decision'], label or f.get('exit', ''))] + f['breaks']
        elif k == 'repeat':                 # implicit close: treat as unconditional loop end
            d = self.g.add('decision', '', self.lane)
            self.g.link(self.front, d)
            self.g.link([(d, '')], f['entry'])
            self.front = [(d, '')] + f['breaks']
        elif k in ('fork', 'split'):
            v = self.g.add('join', '', self.lane)
            self.g.link(f['ends'] + self.front, v)
            self.front = [(v, '')]

    def merge(self, ends):
        if len(ends) > 1:
            v = self.g.add('merge', '', self.lane)
            self.g.link(ends, v)
            self.front = [(v, '')]
        else:
            self.front = list(ends)

    def set_arrow_label(self, label):
        label = normalize(label)
        if not label:
            return
        self.front = [(u, (old + ' / ' + label) if old else label) for u, old in self.front]

    def connector(self, name):
        key = normalize(name)
        if key not in self.connectors:
            self.connectors[key] = self.g.add('connector', name, self.lane)
        return self.connectors[key]

    # -- statements ---------------------------------------------------------------------
    def statement(self, s):
        low = s.lower()
        m = re.match(r'^[\w.-]+:\s*(?=:)', s)                    # alias prefix
        if m:
            return s[m.end():]
        m = re.match(r'^(#[^\s:]*\s*)?:', s)                     # activity
        if m:
            label, rest = self.read_action(s[m.end():])
            v = self.node('action', label)
            self.front = [(v, '')]
            if rest and not re.match(r'^(as\b|\[\[|<<)', rest, re.I):
                return rest
            return None
        m = re.match(r'^(-[-.]*(\[[^\]]*\])?[-.]*(left|right|up|down)?[-.]*>)\s*', s, re.I)
        if m:                                                       # arrow (+ label)
            rest = s[m.end():]
            if rest.startswith(':') or re.match(r'^(if|while|repeat|switch|fork|stop|end)\b', rest, re.I):
                return rest
            self.set_arrow_label(rest.rstrip(';').strip())
            return None
        m = re.match(r'^\|[^|]*\|(?:([^|]*)\|)?', s)                # swimlane
        if m:
            self.lane = normalize((m.group(1) or s[1:s.index('|', 1)]).lstrip('#'))
            return s[m.end():].strip() or None
        if s.startswith('(*)'):
            raise ParseError(f'LEGACY_ACTIVITY_SYNTAX:{self.i + 2}')
        m = re.match(r'^(if|else\s*if|while|switch|case)\s*(?=\()', low)
        if m:
            word = re.sub(r'\s+', '', m.group(1))
            cond, rest = self.read_parens(s[m.end():])
            labs, rest = self.labels_after(rest)
            self.control(word, cond, labs)
            return rest or None
        if re.match(r'^(if|while|switch|else\s*if)\b', low):
            raise ParseError(f'MISSING_CONDITION_PARENTHESES:{self.i + 2}')
        m = re.match(r'^repeat\s*while\b', low)
        if m:
            rest = s[m.end():].strip()
            cond = ''
            if rest.startswith('('):
                cond, rest = self.read_parens(rest)
            labs, rest = self.labels_after(rest)
            self.repeat_while(cond, labs)
            return rest or None
        m = re.match(r'^repeat\b', low)
        if m:
            v = self.node('loop_entry')
            self.stack.append(dict(kind='repeat', entry=v, breaks=[], backward=None))
            self.front = [(v, '')]
            return s[m.end():].strip() or None
        m = re.match(r'^backward\b\s*', low)
        if m:
            j = self.find(('repeat',))
            rest = s[m.end():]
            label = self.read_action(rest[1:])[0] if rest.startswith(':') else ''
            if j is None:
                self.warn('BACKWARD_OUTSIDE_REPEAT')
            else:
                self.stack[j]['backward'] = label
            return None
        for pattern, kinds in ((r'^end\s*if\b', ('if',)), (r'^end\s*switch\b', ('switch',)),
                               (r'^end\s*while\b', ('while',)), (r'^end\s*fork\b', ('fork',)),
                               (r'^end\s*merge\b', ('fork',)), (r'^end\s*split\b', ('split',))):
            m = re.match(pattern, low)
            if m:
                rest = s[m.end():].strip()
                label = ''
                if rest.startswith('('):
                    label, rest = self.read_parens(rest)
                j = self.find(kinds)
                if j is None:
                    self.warn('ORPHAN_CLOSER')
                else:
                    self.unwind_to(j)
                    if pattern.startswith(r'^end\s*merge'):
                        f = self.stack.pop()
                        v = self.g.add('merge', '', self.lane)
                        self.g.link(f['ends'] + self.front, v)
                        self.front = [(v, '')]
                    else:
                        self.close_top(label)
                return rest or None
        if re.match(r'^else\b', low):
            rest = s[4:].strip()
            label = ''
            if rest.startswith('('):
                label, rest = self.read_parens(rest)
            j = self.find(('if',))
            if j is None:
                self.warn('ORPHAN_ELSE')
                return rest or None
            self.unwind_to(j)
            f = self.stack[-1]
            if f['has_else']:
                self.warn('DUPLICATE_ELSE')
            f['ends'] += self.front
            f['has_else'] = True
            self.front = [(f['last'], label)]
            return rest or None
        m = re.match(r'^(fork|split)\s+again\b', low)
        if m:
            j = self.find((m.group(1),))
            if j is None:
                self.warn('ORPHAN_FORK_AGAIN')
            else:
                self.unwind_to(j)
                f = self.stack[-1]
                f['ends'] += self.front
                self.front = [(f['node'], '')]
            return s[m.end():].strip() or None
        m = re.match(r'^(fork|split)\b', low)
        if m:
            v = self.node('fork')
            self.stack.append(dict(kind=m.group(1), node=v, ends=[]))
            self.front = [(v, '')]
            return s[m.end():].strip() or None
        m = re.match(r'^(stop|end|kill|detach|break)\s*$', low)
        if m:
            word = m.group(1)
            if word == 'break':
                j = self.find(('while', 'repeat'))
                if j is None:
                    self.warn('BREAK_OUTSIDE_LOOP')
                    self.node('terminate')
                else:
                    self.stack[j]['breaks'] += self.front
            else:
                self.node('stop' if word in ('stop', 'end') else 'terminate')
            self.front = []
            return None
        if re.match(r'^start\s*$', low):
            if self.front:
                self.warn('START_WITH_OPEN_FLOW')
            v = self.g.add('start', '', self.lane)
            self.front = [(v, '')]
            return None
        # Jumps: goto/label and connectors are represented as connector nodes.
        m = re.match(r'^label\s+(\S+)', low)
        if m:
            v = self.connector(m.group(1))
            self.g.link(self.front, v)
            self.front = [(v, '')]
            self.warn('JUMP_REPRESENTED')
            return None
        m = re.match(r'^goto\s+(\S+)', low)
        if m:
            self.g.link(self.front, self.connector(m.group(1)))
            self.front = []
            self.warn('JUMP_REPRESENTED')
            return None
        m = re.match(r'^\(([^)]*)\)\s*', s)
        if m:
            v = self.connector(m.group(1))
            self.g.link(self.front, v)
            self.front = [(v, '')]
            self.warn('JUMP_REPRESENTED')
            return s[m.end():].strip() or None
        m = re.match(r'^back\s*to\b\s*', low)
        if m:
            rest = s[m.end():]
            label = normalize(self.read_action(rest[1:])[0]) if rest.startswith(':') else ''
            target = next((k for k in range(self.g.n - 1, -1, -1)
                           if self.g.types[k] == 'action' and self.g.labels[k] == label), None)
            if target is None:
                target = self.g.add('action', label, self.lane)
            self.g.link(self.front, target)
            self.front = []
            self.warn('JUMP_REPRESENTED')
            return None
        # Presentation / opaque statements.
        if re.match(r'^(floating\s+)?note\b', low):
            if ':' not in s:
                self.skip_block(r'^end\s*note\b', 'UNTERMINATED_NOTE')
            return None
        m = re.match(r'^(title|header|footer|caption|legend)\b', low)
        if m:
            kw = m.group(1)
            rest = s[m.end():].strip().lower()
            if kw == 'legend' or rest in ('', 'left', 'right', 'center', 'top', 'bottom'):
                self.skip_block(r'^end\s*%s\b' % kw, 'UNTERMINATED_' + kw.upper())
            return None
        if low.startswith('<style>'):
            if '</style>' not in low:
                self.skip_block(r'^</style>', 'UNTERMINATED_STYLE')
            return None
        if re.match(r'^skinparam\b', low):
            depth = s.count('{') - s.count('}')
            while depth > 0:
                nxt = self.next_line()
                if nxt is None:
                    raise ParseError('UNTERMINATED_SKINPARAM:EOF')
                depth += nxt.count('{') - nxt.count('}')
            return None
        if re.match(r'^(hide|show|scale|autonumber|left to right|top to bottom)\b', low):
            return None
        if s.startswith('!'):
            if re.match(r'^!(theme|pragma)\b', low):
                return None
            raise ParseError(f'UNRESOLVED_PREPROCESSOR:{self.i + 2}')
        if re.match(r'^(partition|group|package|rectangle|card)\b', low):
            return (s.split('{', 1)[1].strip() or None) if '{' in s else None
        if s[0] in '{}':
            return s[1:].strip() or None
        self.warn('UNRECOGNIZED_STATEMENT')
        return None

    def control(self, word, cond, labs):
        if word == 'if':
            d = self.node('decision', cond)
            self.stack.append(dict(kind='if', ends=[], last=d, has_else=False))
            self.front = [(d, labs.get('then', labs.get('is', labs.get('equals', ''))))]
        elif word == 'elseif':
            j = self.find(('if',))
            if j is None:
                self.warn('ORPHAN_ELSEIF')
                d = self.node('decision', cond)
                self.front = [(d, labs.get('then', ''))]
                return
            self.unwind_to(j)
            f = self.stack[-1]
            if f['has_else']:
                self.warn('ELSEIF_AFTER_ELSE')
            f['ends'] += self.front
            d = self.g.add('decision', cond, self.lane)
            self.g.link([(f['last'], '')], d)
            f['last'] = d
            self.front = [(d, labs.get('then', ''))]
        elif word == 'while':
            d = self.node('decision', cond)
            self.stack.append(dict(kind='while', decision=d, breaks=[]))
            self.front = [(d, labs.get('is', ''))]
        elif word == 'switch':
            d = self.node('decision', cond)
            self.stack.append(dict(kind='switch', decision=d, ends=[], cases=0))
            self.front = []
        elif word == 'case':
            j = self.find(('switch',))
            if j is None:
                self.warn('ORPHAN_CASE')
                return
            self.unwind_to(j)
            f = self.stack[-1]
            if f['cases']:
                f['ends'] += self.front
            f['cases'] += 1
            self.front = [(f['decision'], cond)]

    def repeat_while(self, cond, labs):
        j = self.find(('repeat',))
        if j is None:
            self.warn('ORPHAN_REPEAT_WHILE')
            d = self.node('decision', cond)
            self.front = [(d, labs.get('not', ''))]
            return
        self.unwind_to(j)
        f = self.stack.pop()
        d = self.node('decision', cond)
        back = [(d, labs.get('is', ''))]
        if f['backward'] is not None:
            b = self.g.add('action', f['backward'], self.lane)
            self.g.link(back, b)
            back = [(b, '')]
        self.g.link(back, f['entry'])
        self.front = [(d, labs.get('not', ''))] + f['breaks']

    def run(self):
        in_comment, tail = False, None
        while self.i < len(self.lines):
            s = (self.lines[self.i] if tail is None else tail).strip()
            tail = None
            if in_comment:
                p = s.find("'/")
                if p < 0:
                    self.i += 1
                    continue
                s, in_comment = s[p + 2:].strip(), False
            if s.startswith("/'"):
                p = s.find("'/", 2)
                if p < 0:
                    in_comment = True
                    self.i += 1
                    continue
                tail = s[p + 2:].strip() or None
                if tail is None:
                    self.i += 1
                continue
            if not s or s.startswith("'"):
                self.i += 1
                continue
            tail = self.statement(s)
            if tail is None:
                self.i += 1
        if in_comment:
            raise ParseError('UNTERMINATED_BLOCK_COMMENT:EOF')
        while self.stack:
            self.warn('IMPLICIT_CLOSE_' + self.stack[-1]['kind'].upper())
            self.close_top()
        return self.g


def parse_diagram(text):
    """Return (graph or None, error string, warnings string, notes string)."""
    try:
        lines, notes = extract_block(text)
    except ParseError as exc:
        return None, str(exc), '', ''
    builder = GraphBuilder(lines)
    try:
        g = builder.run()
    except ParseError as exc:
        return None, str(exc), ' | '.join(dict.fromkeys(builder.warnings)), ' | '.join(notes)
    if g.n == 0:
        return None, 'EMPTY_GRAPH', '', ' | '.join(notes)
    return g, '', ' | '.join(dict.fromkeys(builder.warnings)), ' | '.join(notes)


# ---------------------------------------------------------------------------
# 4. Graph edit distance: exact costs, upper bounds (IPFP), lower bounds
# ---------------------------------------------------------------------------
#
# Cost model (all variants): node insertion/deletion 1; node substitution 1 if the
# node types differ, otherwise 0 (struct) or the label distance for text-bearing
# nodes (full: token distance; full_char: character distance); edge insertion/
# deletion 1; edge substitution 0 (struct) or the guard-label distance (full
# variants). Parallel edges between the same node pair are matched by minimum-cost
# assignment. Every cost is a metric-compatible value in [0, 1] per element, so
# 0 <= GED <= n1 + n2 + m1 + m2.

class Prepared:
    def __init__(self, g):
        self.g = g
        self.n, self.m = g.n, g.m
        self.A = g.adjacency()
        self.out, self.inc = g.degrees()
        self.groups = g.edge_groups()
        self.types = np.array(g.types)


@lru_cache(maxsize=200000)
def edge_multiset_cost(a, b, variant):
    if variant == 'struct':
        return float(abs(len(a) - len(b)))
    dist = LABEL_DISTANCE[variant]
    ca, cb = Counter(a), Counter(b)
    common = ca & cb
    ra, rb = list((ca - common).elements()), list((cb - common).elements())
    if not ra or not rb:
        return float(len(ra) + len(rb))
    C = np.array([[dist(x, y) for y in rb] for x in ra])
    r, c = linear_sum_assignment(C)
    return float(C[r, c].sum() + abs(len(ra) - len(rb)))


def node_cost_matrix(G, H, variant):
    C = (G.types[:, None] != H.types[None, :]).astype(float)
    if variant != 'struct':
        dist = LABEL_DISTANCE[variant]
        for i, (t, a) in enumerate(zip(G.g.types, G.g.labels)):
            if t not in TEXT_TYPES:
                continue
            for j in np.where(H.types == t)[0]:
                C[i, j] = dist(a, H.g.labels[j])
    return C


def exact_cost(G, H, mapping, variant, NC):
    """Cost of the edit path induced by mapping (tuple: g node -> h node or -1)."""
    mapped = [(i, j) for i, j in enumerate(mapping) if j >= 0]
    cost = (G.n - len(mapped)) + (H.n - len(mapped)) + sum(NC[i, j] for i, j in mapped)
    used = set()
    for (u, v), labs in G.groups.items():
        mu, mv = mapping[u], mapping[v]
        if mu < 0 or mv < 0 or (mu, mv) not in H.groups:
            cost += len(labs)
            continue
        used.add((mu, mv))
        cost += edge_multiset_cost(tuple(sorted(labs)), tuple(sorted(H.groups[(mu, mv)])), variant)
    cost += sum(len(l) for k, l in H.groups.items() if k not in used)
    return float(cost)


def augmented(G, H, NC):
    """Square (n+m) LSAP/QAP formulation with deletion/insertion dummies."""
    n, m = G.n, H.n
    N = n + m
    C = np.full((N, N), BIG)
    C[:n, :m] = NC
    C[np.arange(n), m + np.arange(n)] = 1.0
    C[n + np.arange(m), np.arange(m)] = 1.0
    C[n:, m:] = 0.0
    Ag = np.zeros((N, N))
    Ag[:n, :n] = G.A
    Ah = np.zeros((N, N))
    Ah[:m, :m] = H.A
    return C, Ag, Ah


def branch_matrix(G, H, NC):
    """BRANCH lower-bound LSAP matrix: node cost + half the incident-edge LSAP cost
    (edge labels ignored, which keeps the bound valid for the label variants)."""
    n, m = G.n, H.n
    N = n + m
    C = np.full((N, N), BIG)
    C[:n, :m] = NC + 0.5 * (np.abs(G.out[:, None] - H.out[None, :]) +
                            np.abs(G.inc[:, None] - H.inc[None, :]))
    C[np.arange(n), m + np.arange(n)] = 1.0 + 0.5 * (G.out + G.inc)
    C[n + np.arange(m), np.arange(m)] = 1.0 + 0.5 * (H.out + H.inc)
    C[n:, m:] = 0.0
    return C


def lsap_mapping(C, n, m):
    r, c = linear_sum_assignment(C)
    cols = np.empty(len(r), int)
    cols[r] = c
    mapping = tuple(int(j) if j < m else -1 for j in cols[:n])
    return mapping, float(C[r, c].sum())


def perm_from_mapping(mapping, n, m):
    """Complete a partial mapping to an (n+m) permutation matrix."""
    N = n + m
    X = np.zeros((N, N))
    used_cols = set()
    for i, j in enumerate(mapping):
        col = j if j >= 0 else m + i
        X[i, col] = 1
        used_cols.add(col)
    free_cols = [c for c in range(N) if c not in used_cols]
    for k, col in enumerate(free_cols):
        X[n + k, col] = 1
    return X


def alignment_mapping(NC, n, m):
    """Needleman-Wunsch alignment of the node sequences (source order), gap cost 1."""
    D = np.zeros((n + 1, m + 1))
    D[:, 0] = np.arange(n + 1)
    D[0, :] = np.arange(m + 1)
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            D[i, j] = min(D[i - 1, j - 1] + NC[i - 1, j - 1], D[i - 1, j] + 1, D[i, j - 1] + 1)
    mapping = [-1] * n
    i, j = n, m
    while i > 0 and j > 0:
        if abs(D[i, j] - (D[i - 1, j - 1] + NC[i - 1, j - 1])) < 1e-12:
            if NC[i - 1, j - 1] < 1:
                mapping[i - 1] = j - 1
            i, j = i - 1, j - 1
        elif abs(D[i, j] - (D[i - 1, j] + 1)) < 1e-12:
            i -= 1
        else:
            j -= 1
    return tuple(mapping)


def ipfp(C, Ag, Ah, x0, n, m, maxit):
    """Integer Projected Fixed Point on f(X) = <C,X> - 2<Ag, X Ah X^T> (+ const).
    Returns the discrete mappings visited (each is a feasible edit path)."""
    x = x0.copy()
    visited = []
    for _ in range(maxit):
        grad = C - 2 * (Ag @ x @ Ah.T + Ag.T @ x @ Ah)
        mapping, _ = lsap_mapping(grad, n, m)
        visited.append(mapping)
        b = perm_from_mapping(mapping, n, m)
        d = b - x
        alpha = float((grad * d).sum())
        if alpha > -1e-9:
            break
        beta = float(-2 * (Ag * (d @ Ah @ d.T)).sum())
        t = 1.0 if beta <= 0 else min(1.0, -alpha / (2 * beta))
        x = x + t * d
    return visited


def isomorphic(G, H, variant):
    """Exact identity test (VF2) for the given variant; returns mapping or None."""
    import networkx as nx
    from networkx.algorithms import isomorphism as iso
    if G.n != H.n or G.m != H.m or sorted(G.g.types) != sorted(H.g.types):
        return None

    def build(P):
        D = nx.DiGraph()
        for i, (t, l) in enumerate(zip(P.g.types, P.g.labels)):
            D.add_node(i, t=t, l=l if (variant != 'struct' and t in TEXT_TYPES) else '')
        for (u, v), labs in P.groups.items():
            D.add_edge(u, v, labs=tuple(sorted(labs)) if variant != 'struct' else len(labs))
        return D
    gm = iso.DiGraphMatcher(build(G), build(H),
                            node_match=lambda a, b: a['t'] == b['t'] and a['l'] == b['l'],
                            edge_match=lambda a, b: a['labs'] == b['labs'])
    if not gm.is_isomorphic():
        return None
    return tuple(gm.mapping[i] for i in range(G.n))


def compare(g, h, seed=0, restarts=5, maxit=50, milp_variants=('struct', 'full'), time_limit=10.0):
    """GED upper and lower bounds for all variants.

    1. Multi-start IPFP produces candidate edit paths; every candidate is scored under
       every variant (shared pool), so struct <= full holds for the reported values.
    2. Lower bounds: BRANCH and node-assignment + edge-count bounds.
    3. For variants in milp_variants, an exact MILP is solved under a time limit;
       its incumbent joins the pool and its dual bound tightens the lower bound.
    4. If the lower bound is 0 but the upper bound is not, VF2 decides identity.
    """
    key = lambda x: (tuple(x.types), tuple(x.labels), tuple(x.edges))
    if key(g) > key(h):
        g, h = h, g
    G, H = Prepared(g), Prepared(h)
    n, m = G.n, H.n
    rng = np.random.default_rng(seed)
    NCs = {v: node_cost_matrix(G, H, v) for v in VARIANTS}
    pool, lower = {tuple([-1] * n)}, {}
    for v in VARIANTS:
        NC = NCs[v]
        C, Ag, Ah = augmented(G, H, NC)
        bm, lb_branch = lsap_mapping(branch_matrix(G, H, NC), n, m)
        nm, lb_nodes = lsap_mapping(C, n, m)
        lower[v] = max(lb_branch, lb_nodes + abs(G.m - H.m))
        inits = [bm, nm, alignment_mapping(NC, n, m)]
        for _ in range(restarts):
            perm = rng.permutation(n + m)
            inits.append(tuple(int(j) if j < m else -1 for j in perm[:n]))
        for init in inits:
            pool.add(init)
            pool.update(ipfp(C, Ag, Ah, perm_from_mapping(init, n, m), n, m, maxit))

    def best(v):
        costs = {mp: exact_cost(G, H, mp, v, NCs[v]) for mp in pool}
        return min(costs.values())
    ub = {v: best(v) for v in VARIANTS}
    status = {v: 'not_run' for v in VARIANTS}
    for v in VARIANTS:
        if v in milp_variants and ub[v] - lower[v] > 1e-9:
            mp, lb, status[v] = milp_ged(G, H, v, NCs[v], time_limit)
            lower[v] = max(lower[v], lb)
            if mp is not None:
                pool.add(mp)
    ub = {v: best(v) for v in VARIANTS}                          # re-score enlarged pool
    results = {}
    denom = G.n + H.n + G.m + H.m
    for v in VARIANTS:
        lb = lower[v]
        if v == 'struct':
            lb = np.ceil(lb - 1e-6)                              # structural costs are integers
        identity = 'identical' if ub[v] < 1e-12 else ('different' if lb > 1e-12 else 'unknown')
        if identity == 'unknown':
            iso_map = isomorphic(G, H, v)
            if iso_map is not None:
                pool.add(iso_map)
                ub[v] = exact_cost(G, H, iso_map, v, NCs[v])
                identity = 'identical'
            else:
                identity = 'different'
                if v == 'struct':
                    lb = max(lb, 1.0)
        lb = min(lb, ub[v])
        results[v] = dict(ged=ub[v], ged_lb=lb, certified=bool(ub[v] - lb < 1e-6),
                          milp=status[v], identity=identity, denom=denom,
                          sim=1 - ub[v] / denom if denom else 1.0,
                          sim_lb=1 - lb / denom if denom else 1.0)
    if results['struct']['ged'] > results['full']['ged'] + 1e-9:
        raise RuntimeError('Shared-pool invariant violated')
    return results


def exact_ged_struct(g, h, timeout):
    """Exact structural GED via NetworkX A* (for validation). Returns (value, proven)."""
    import networkx as nx

    def build(x):
        D = nx.DiGraph()
        for i, t in enumerate(x.types):
            D.add_node(i, t=t)
        for (u, v), labs in x.edge_groups().items():
            D.add_edge(u, v, c=len(labs))
        return D
    start, best = time.time(), None
    for _, _, cost in nx.optimize_edit_paths(
            build(g), build(h),
            node_subst_cost=lambda a, b: 0.0 if a['t'] == b['t'] else 1.0,
            node_del_cost=lambda a: 1.0, node_ins_cost=lambda a: 1.0,
            edge_subst_cost=lambda a, b: float(abs(a['c'] - b['c'])),
            edge_del_cost=lambda a: float(a['c']), edge_ins_cost=lambda a: float(a['c']),
            timeout=timeout):
        best = cost
    return best, (time.time() - start) < timeout


def milp_ged(G, H, variant, NC, time_limit):
    """Exact GED by mixed-integer programming (F2 formulation, Lerouge et al., 2017,
    adapted to directed multigraphs), solved with HiGHS under a time limit.

    Returns (mapping or None, lower bound, status). If the time limit is reached the
    lower bound is HiGHS' dual bound, so it remains valid.
    """
    from scipy.optimize import milp, LinearConstraint, Bounds
    from scipy.sparse import coo_matrix
    n, m = G.n, H.n
    eg, eh = G.g.edges, H.g.edges
    mg, mh = len(eg), len(eh)
    nx_, ny = n * m, mg * mh
    cx = (NC - 2.0).ravel()
    if variant == 'struct' or not mg or not mh:
        es = np.zeros((mg, mh))
    else:
        dist = LABEL_DISTANCE[variant]
        es = np.array([[dist(a[2], b[2]) for b in eh] for a in eg])
    cy = (es - 2.0).ravel()
    c = np.r_[cx, cy]
    const = n + m + mg + mh
    rows, cols, vals, ub = [], [], [], []
    r = 0
    for i in range(n):                                   # each g node mapped at most once
        rows += [r] * m; cols += [i * m + k for k in range(m)]; vals += [1.0] * m; ub.append(1); r += 1
    for k in range(m):                                   # each h node used at most once
        rows += [r] * n; cols += [i * m + k for i in range(n)]; vals += [1.0] * n; ub.append(1); r += 1
    for b in range(mh):                                  # each h edge used at most once
        rows += [r] * mg; cols += [nx_ + a * mh + b for a in range(mg)]; vals += [1.0] * mg
        ub.append(1); r += 1
    src = defaultdict(list)
    tgt = defaultdict(list)
    for b, (k, l, _) in enumerate(eh):
        src[k].append(b)
        tgt[l].append(b)
    for a, (i, j, _) in enumerate(eg):                    # edge matching implies endpoint mapping
        for k in range(m):
            for side, node, bs in (('s', i, src.get(k, [])), ('t', j, tgt.get(k, []))):
                if not bs:
                    continue
                rows += [r] * (len(bs) + 1)
                cols += [nx_ + a * mh + b for b in bs] + [node * m + k]
                vals += [1.0] * len(bs) + [-1.0]
                ub.append(0); r += 1
    A = coo_matrix((vals, (rows, cols)), shape=(r, nx_ + ny)).tocsr()
    res = milp(c=c, constraints=LinearConstraint(A, -np.inf, np.array(ub, float)),
               integrality=np.ones(nx_ + ny), bounds=Bounds(0, 1),
               options={'time_limit': float(time_limit), 'disp': False})
    lb = const + res.mip_dual_bound if res.mip_dual_bound is not None and np.isfinite(res.mip_dual_bound) else 0.0
    mapping = None
    if res.x is not None:
        X = res.x[:nx_].reshape(n, m)
        mapping = tuple(int(np.argmax(X[i])) if X[i].max() > 0.5 else -1 for i in range(n))
    status = 'optimal' if res.status == 0 else ('time_limit' if res.status == 1 else f'status_{res.status}')
    return mapping, max(0.0, lb), status


# ---------------------------------------------------------------------------
# 5. Data loading, pair scoring and chance baselines
# ---------------------------------------------------------------------------

def load_book(path, model, sheet='auto'):
    book = pd.ExcelFile(path)
    if sheet == 'auto':
        sheet = 'Reordered' if 'Reordered' in book.sheet_names else book.sheet_names[0]
    df = pd.read_excel(book, sheet_name=sheet, dtype=object)
    missing = {'User Story', *TEMPS} - set(df.columns)
    if missing:
        raise ValueError(f'{path}: missing columns {sorted(missing)}')
    if len(df) == 0 or len(df) % 2:
        raise ValueError(f'{path}: expected an even, non-zero number of rows')
    rows, seen = [], set()
    for i in range(0, len(df), 2):
        s1, s2 = df.iloc[i]['User Story'], df.iloc[i + 1]['User Story']
        if not isinstance(s1, str) or not s1.strip() or s1 != s2:
            raise ValueError(f'{path}: rows {i + 2},{i + 3} are not a run pair of one story')
        if s1 in seen:
            raise ValueError(f'{path}: story repeated across pairs at row {i + 2}')
        seen.add(s1)
        sid = hashlib.sha256(s1.encode('utf-8')).hexdigest()[:16]
        for t in TEMPS:
            for run, ix in ((1, i), (2, i + 1)):
                rows.append(dict(model=model, story_id=sid, story=s1, temperature=t, run=run,
                                 excel_row=ix + 2, sheet=sheet, source=df.iloc[ix][t]))
    return pd.DataFrame(rows)


def _score_job(job):
    key, g, h, opts = job
    seed = int(hashlib.sha256(repr(key).encode()).hexdigest()[:8], 16)
    t0 = time.time()
    res = compare(g, h, seed=seed, restarts=opts['restarts'], maxit=opts['maxit'],
                  milp_variants=opts['milp_variants'], time_limit=opts['time_limit'])
    return key, res, time.time() - t0


def run_jobs(jobs, n_jobs, label, cache_path=None):
    """Score jobs; results are appended to a JSONL cache so interrupted runs resume."""
    done = {}
    if cache_path is not None and cache_path.exists():
        for line in cache_path.read_text(encoding='utf-8').splitlines():
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue                                      # partially written last line
            done[tuple(rec['key'])] = (tuple(rec['key']), rec['res'], rec['seconds'])
    todo = [j for j in jobs if tuple(j[0]) not in done]
    if done:
        print(f'  {label}: {len(jobs) - len(todo)} results loaded from cache', flush=True)
    out = [done[tuple(j[0])] for j in jobs if tuple(j[0]) in done]
    fh = cache_path.open('a', encoding='utf-8') if cache_path is not None else None
    t0 = time.time()

    def record(r):
        out.append(r)
        if fh is not None:
            fh.write(json.dumps(dict(key=list(r[0]), res=r[1], seconds=r[2])) + '\n')
            fh.flush()
    try:
        if n_jobs > 1:
            from multiprocessing import Pool
            with Pool(n_jobs) as pool:
                for k, r in enumerate(pool.imap_unordered(_score_job, todo, chunksize=2), 1):
                    record(r)
                    if k % 100 == 0:
                        print(f'  {label}: {k}/{len(todo)} ({time.time() - t0:.0f}s)', flush=True)
        else:
            for k, job in enumerate(todo, 1):
                record(_score_job(job))
                if k % 100 == 0:
                    print(f'  {label}: {k}/{len(todo)} ({time.time() - t0:.0f}s)', flush=True)
    finally:
        if fh is not None:
            fh.close()
    return out


def flatten(key_cols, key, res, seconds):
    rec = dict(zip(key_cols, key), seconds=seconds)
    for v, r in res.items():
        for k, val in r.items():
            rec[f'{k}_{v}'] = val
        # HiGHS proves optimality up to its relative MIP gap (1e-4); use the same tolerance.
        rec[f'certified_{v}'] = bool(r['ged'] - r['ged_lb'] <= 1e-4 * max(1.0, r['ged']) + 1e-6)
    rec['denom'] = res['struct']['denom']
    return rec


def auc(same, cross):
    """P(same-story similarity > cross-story similarity), ties count 1/2."""
    same, cross = np.asarray(same, float), np.asarray(cross, float)
    if not len(same) or not len(cross):
        return np.nan
    u = stats.mannwhitneyu(same, cross, alternative='two-sided').statistic
    return float(u / (len(same) * len(cross)))


# ---------------------------------------------------------------------------
# 6. Statistics (same framework as the DMC analysis)
# ---------------------------------------------------------------------------

def cluster_bootstrap_means(df, value, groups, story_index, W):
    out = []
    data = df.dropna(subset=[value])
    for key, g in data.groupby(groups, sort=False):
        agg = g.groupby('story_id')[value].agg(['sum', 'count'])
        pos = agg.index.map(story_index).to_numpy()
        num, den = W[:, pos] @ agg['sum'].to_numpy(float), W[:, pos] @ agg['count'].to_numpy(float)
        with np.errstate(invalid='ignore', divide='ignore'):
            boot = num / den
        key = key if isinstance(key, tuple) else (key,)
        out.append(dict(zip(groups, key), metric=value, n=len(g), mean=float(g[value].mean()),
                        ci_low=float(np.nanpercentile(boot, 2.5)),
                        ci_high=float(np.nanpercentile(boot, 97.5))))
    return pd.DataFrame(out)


def holm(ps):
    ps = np.asarray(ps, float)
    out = np.full(len(ps), np.nan)
    idx = np.where(np.isfinite(ps))[0]
    order = idx[np.argsort(ps[idx])]
    prev, m = 0.0, len(idx)
    for k, i in enumerate(order):
        prev = max(prev, min(1.0, (m - k) * ps[i]))
        out[i] = prev
    return out


def rank_biserial(x, y):
    d = np.asarray(x, float) - np.asarray(y, float)
    d = d[np.abs(d) > 1e-12]
    if len(d) == 0:
        return 0.0
    r = stats.rankdata(np.abs(d))
    return float((r[d > 0].sum() - r[d < 0].sum()) / r.sum())


def wilcoxon_p(x, y):
    d = np.round(np.asarray(x, float) - np.asarray(y, float), 12)
    if np.all(d == 0):
        return 1.0
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        return float(stats.wilcoxon(d, zero_method='pratt', alternative='two-sided').pvalue)


def friedman(arrays):
    mat = np.round(np.column_stack(arrays), 12)
    if np.all(mat == mat[:, :1]):
        return 0.0, 1.0
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        res = stats.friedmanchisquare(*[mat[:, j] for j in range(mat.shape[1])])
    if not (np.isfinite(res.statistic) and np.isfinite(res.pvalue)):
        raise RuntimeError('Non-finite Friedman result')
    return float(res.statistic), float(res.pvalue)


def matched_family(df, value, compare_col, levels, family, strata_col=None, strata=(None,)):
    omni, pw = [], []
    for stratum in strata:
        sub = df if stratum is None else df[df[strata_col] == stratum]
        wide = (sub.groupby(['story_id', compare_col])[value].mean()
                .unstack().reindex(columns=list(levels)))
        n_avail = len(wide)
        wide = wide.dropna()
        n, k = len(wide), len(levels)
        ctx = 'all' if stratum is None else stratum
        if n < 3:
            omni.append(dict(family=family, metric=value, context=ctx, n_stories=n, status='insufficient data'))
            continue
        arrays = [wide[l].to_numpy(float) for l in levels]
        if k >= 3:
            chi, p = friedman(arrays)
            omni.append(dict(family=family, metric=value, context=ctx, test='Friedman', n_stories=n,
                             n_excluded=n_avail - n, k=k, chi2=chi, df=k - 1, p=p,
                             kendalls_W=chi / (n * (k - 1)), status='ok'))
        for a, b in combinations(levels, 2):
            x, y = wide[a].to_numpy(float), wide[b].to_numpy(float)
            pw.append(dict(family=family, metric=value, context=ctx, comparison=f'{a} vs {b}',
                           n_stories=n, mean_a=x.mean(), mean_b=y.mean(), mean_diff=float(np.mean(x - y)),
                           median_diff=float(np.median(x - y)), rank_biserial=rank_biserial(x, y),
                           p=wilcoxon_p(x, y)))
    omni, pw = pd.DataFrame(omni), pd.DataFrame(pw)
    if len(omni) and 'p' in omni:
        omni['p_holm'] = holm(omni['p'].to_numpy(float))
    if len(pw):
        pw['p_holm'] = holm(pw['p'].to_numpy(float))
    return omni, pw


def run_matched_tests(pairs, models, outcomes):
    omnis, pws = [], []
    for value in outcomes:
        for args in ((pairs, value, 'model', models, 'models_pooled_over_temperature'),
                     (pairs, value, 'model', models, 'models_within_temperature', 'temperature', TEMPS),
                     (pairs, value, 'temperature', TEMPS, 'temperatures_within_model', 'model', models)):
            o, p = matched_family(*args)
            omnis.append(o)
            pws.append(p)
    return pd.concat(omnis, ignore_index=True), pd.concat(pws, ignore_index=True)


def gee_models(data, outcome, label):
    import statsmodels.api as sm
    import statsmodels.formula.api as smf
    d = data.dropna(subset=[outcome]).copy()
    d['y'] = d[outcome].astype(float)
    d['size'] = np.log(d['denom'].astype(float).clip(lower=1))
    tests, coefs = [], []
    for adjusted in (False, True):
        formula = 'y ~ C(model, Sum) * C(temperature, Sum)' + (' + size' if adjusted else '')
        base = dict(analysis=label, outcome=outcome, size_adjusted=adjusted, n_obs=len(d),
                    n_clusters=d.story_id.nunique())
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                res = smf.gee(formula, groups='story_id', data=d, cov_struct=sm.cov_struct.Exchangeable(),
                              family=sm.families.Gaussian()).fit()
                wald = res.wald_test_terms(scalar=True).summary_frame()
        except Exception as exc:
            tests.append(dict(base, term='(model)', status=f'failed: {exc}'))
            continue
        for term, row in wald.iterrows():
            if term == 'Intercept':
                continue
            name = {'C(model, Sum)': 'model', 'C(temperature, Sum)': 'temperature',
                    'C(model, Sum):C(temperature, Sum)': 'model x temperature',
                    'size': 'log(size)'}.get(term, term)
            tests.append(dict(base, term=name, chi2=float(row['chi2']), df=int(row['df constraint']),
                              p=float(row['P>chi2']), status='ok'))
        ci = res.conf_int()
        for term in res.params.index:
            coefs.append(dict(base, term=term, estimate=res.params[term], se=res.bse[term],
                              ci_low=ci.loc[term, 0], ci_high=ci.loc[term, 1], p=res.pvalues[term]))
    return pd.DataFrame(tests), pd.DataFrame(coefs)


# ---------------------------------------------------------------------------
# 7. Figures and report
# ---------------------------------------------------------------------------

def fmt(x, digits=3):
    if isinstance(x, (float, np.floating)):
        return '–' if not np.isfinite(x) else f'{x:.{digits}f}'
    return str(x)


def fmt_p(p):
    return '–' if not np.isfinite(p) else ('<0.001' if p < 0.001 else f'{p:.3f}')


def md_table(df):
    cols = list(df.columns)
    lines = ['| ' + ' | '.join(map(str, cols)) + ' |', '|' + '---|' * len(cols)]
    for _, r in df.iterrows():
        lines.append('| ' + ' | '.join(
            fmt_p(r[c]) if str(c).startswith('p') and isinstance(r[c], (float, np.floating)) else fmt(r[c])
            for c in cols) + ' |')
    return '\n'.join(lines)


def ci_cell(row, digits=3):
    return f"{row['mean']:.{digits}f} [{row.ci_low:.{digits}f}, {row.ci_high:.{digits}f}]"


def make_figures(desc, base, models, outdir):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    outdir.mkdir(exist_ok=True)
    files = []
    for metric, title, fname in (
            ('cc_struct', 'Chance-corrected structural similarity', 'fig1_cc_struct.png'),
            ('cc_full', 'Chance-corrected label-aware similarity', 'fig2_cc_full.png')):
        sub = desc[(desc.metric == metric) & (desc.temperature != 'all')]
        fig, ax = plt.subplots(figsize=(8, 4.2))
        width = 0.8 / len(TEMPS)
        for j, t in enumerate(TEMPS):
            s = sub[sub.temperature == t].set_index('model').reindex(models)
            x = np.arange(len(models)) + (j - 1) * width
            ax.bar(x, s['mean'], width, yerr=np.vstack([s['mean'] - s.ci_low, s.ci_high - s['mean']]),
                   capsize=3, label=t)
        ax.set_xticks(np.arange(len(models)), models)
        ax.axhline(0, color='grey', lw=0.8)
        ax.set_ylim(min(0, sub.ci_low.min() - 0.05), 1.1)
        ax.set_title(title + ' (0 = unrelated stories, 1 = identical)')
        ax.set_ylabel('Mean (95% story-cluster CI)')
        ax.legend(frameon=False, ncol=3, loc='upper center')
        fig.tight_layout()
        fig.savefig(outdir / fname, dpi=150)
        plt.close(fig)
        files.append(fname)
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.2), sharey=True)
    for ax, v in zip(axes, ('struct', 'full')):
        s = desc[(desc.metric == f'sim_{v}') & (desc.temperature == 'all')].set_index('model').reindex(models)
        b = base[base.variant == v].groupby('model').baseline.mean().reindex(models)
        x = np.arange(len(models))
        ax.bar(x, s['mean'], 0.6, yerr=np.vstack([s['mean'] - s.ci_low, s.ci_high - s['mean']]),
               capsize=3, label='same story (run 1 vs run 2)')
        ax.scatter(x, b, color='black', marker='_', s=600, zorder=3, label='different stories (baseline)')
        ax.set_xticks(x, models)
        ax.set_ylim(0, 1.25)
        ax.set_title(f'Raw GED similarity: {v}')
        ax.legend(frameon=False, loc='upper center', fontsize=8, ncol=2)
    axes[0].set_ylabel('1 - GED / (|V1|+|V2|+|E1|+|E2|)')
    fig.tight_layout()
    fig.savefig(outdir / 'fig3_raw_vs_baseline.png', dpi=150)
    plt.close(fig)
    files.append('fig3_raw_vs_baseline.png')
    return files


def build_report(c):
    pairs, desc, models = c['pairs'], c['desc'], c['models']
    L = ['# Graph Edit Distance (GED) analysis', '',
         f'Generated by `ged_analysis.py` ({VERSION}). Inputs: ' +
         ', '.join(f'{m} = `{p.name}`' for m, p in c['books']) + '.',
         'Definitions are in `methodology.md`; every number is backed by a CSV in this folder.', '']
    L += ['## 1. Parsing', '', md_table(c['parse_summary']), '']
    if len(c['failures']):
        L += ['Diagrams that could not be converted to a graph (pairs containing them are scored as '
              'worst case in the primary analysis and excluded in the sensitivity analysis):', '',
              md_table(c['failures']), '']
    L += ['## 2. Quality of the GED computation', '',
          'Upper bound = cost of the best edit path found (multi-start IPFP + MILP incumbent). Lower bound = '
          'max(BRANCH, assignment bound, MILP dual bound). *Certified* = bounds coincide, i.e. the reported '
          'distance is the exact GED.', '', md_table(c['quality']), '']
    if c.get('validation') is not None and len(c['validation']):
        v = c['validation']
        L += [f"Independent validation against NetworkX exact A* on {len(v)} small pairs "
              f"(structural variant): reported distance equals the exact GED in "
              f"{int((v.abs_error < 1e-9).sum())} of {len(v)}; lower bound valid in "
              f"{int((v.lb_valid).sum())} of {len(v)}; mean absolute error {v.abs_error.mean():.3f}.", '']
    L += ['## 3. Chance baselines', '',
          'Baseline = mean similarity between diagrams of *different* user stories (same model and temperature, '
          'run 1 of one story vs run 2 of another; the same story pairs are used for every model). '
          'Chance-corrected similarity = (similarity − baseline) / (1 − baseline): 0 means "no more similar than '
          'diagrams for unrelated stories", 1 means identical. AUC = probability that a same-story pair is more '
          'similar than a different-story pair.', '']
    b = c['baselines'].copy()
    b = b[b.variant.isin(['struct', 'full'])]
    L += [md_table(b[['model', 'temperature', 'variant', 'n_pairs', 'baseline', 'certified_share', 'auc']]), '']
    L += ['## 4. Run-to-run structural reproducibility', '']
    rows = []
    for (m, t), _ in pairs.groupby(['model', 'temperature'], sort=False):
        row = dict(model=m, temperature=t)
        for metric, name in (('cc_struct', 'CC struct'), ('cc_full', 'CC label-aware'),
                             ('sim_struct', 'Raw struct'), ('identical_struct', 'Identical struct'),
                             ('identical_full', 'Identical incl. labels')):
            r = desc[(desc.metric == metric) & (desc.model == m) & (desc.temperature == t)].iloc[0]
            row[name] = ci_cell(r)
        rows.append(row)
    rt = pd.DataFrame(rows)
    rt['model'] = pd.Categorical(rt.model, models)
    L += ['CC = chance-corrected similarity (primary outcomes). Means with 95% story-cluster bootstrap CIs.', '',
          md_table(rt.sort_values(['model', 'temperature'])), '']
    pooled = desc[desc.temperature == 'all']
    t = pd.DataFrame({'model': models})
    for metric, name in (('cc_struct', 'CC struct'), ('cc_full', 'CC label-aware'),
                         ('sim_struct', 'Raw struct'), ('sim_full', 'Raw label-aware')):
        s = pooled[pooled.metric == metric].set_index('model').reindex(models)
        t[name] = [ci_cell(r) for _, r in s.iterrows()]
    L += ['Pooled over temperatures:', '', md_table(t), '']
    L += ['## 5. Hypothesis tests', '',
          'Matched tests on story-level means; Holm adjustment within each family; Kendall\'s W and '
          'matched rank-biserial r as effect sizes (r > 0: first level higher).', '']
    om = c['omni']
    L += [md_table(om[[x for x in ['family', 'metric', 'context', 'n_stories', 'chi2', 'df', 'p', 'p_holm',
                                   'kendalls_W'] if x in om]]), '']
    pw = c['pairwise']
    sig = pw[(pw.p_holm < 0.05) & (pw.family == 'models_pooled_over_temperature') &
             pw.metric.isin(['cc_struct', 'cc_full'])]
    L += [f"{int((pw.p_holm < 0.05).sum())} of {len(pw)} pairwise comparisons are significant after Holm "
          "adjustment (`tests_pairwise.csv`). Significant pooled model comparisons on the primary outcomes:", '',
          md_table(sig[['metric', 'comparison', 'mean_a', 'mean_b', 'mean_diff', 'rank_biserial', 'p_holm']])
          if len(sig) else 'None.', '']
    tw = pw[(pw.family == 'temperatures_within_model') & (pw.p_holm < 0.05) & pw.metric.isin(['cc_struct', 'cc_full'])]
    L += ['Significant temperature effects within models (primary outcomes):', '',
          md_table(tw[['metric', 'context', 'comparison', 'mean_diff', 'rank_biserial', 'p_holm']])
          if len(tw) else 'None.', '']
    g = c['gee_tests']
    L += ['GEE (story clusters, exchangeable working correlation, robust SEs, sum-to-zero coding); the '
          'size-adjusted model adds log(|V1|+|V2|+|E1|+|E2|).', '',
          md_table(g[[x for x in ['analysis', 'outcome', 'size_adjusted', 'term', 'chi2', 'df', 'p', 'status'] if x in g]]), '']
    L += ['## 6. Sensitivity analyses', '',
          'Columns: primary; parse failures excluded; lower-bound distances (optimistic bracket of the true GED); '
          'character-level label costs; certified pairs only (selected subset, descriptive).', '',
          md_table(c['sensitivity']), '', 'Pooled Friedman test across models under each definition:', '',
          md_table(c['sens_tests']), '']
    L += ['## Limitations', '',
          '- GED compares the control-flow graph as written; identical graphs can still differ in meaning, and '
          'label costs are lexical (stemmed content-word overlap), not semantic.',
          '- Pairs with a MILP time-out are bracketed by [lower, upper]; the lower-bound sensitivity analysis shows '
          'how much conclusions could move.',
          '- Baselines are estimated from a finite sample of different-story pairs; their uncertainty is not '
          'propagated into the confidence intervals of chance-corrected similarity.',
          '- Two runs per condition; run independence cannot be verified from the workbooks.',
          '- Jumps (goto/label/connectors) are represented as connector nodes, a simplification of their semantics.', '']
    if c.get('figures'):
        L += ['## Figures', ''] + [f'![{f}](figures/{f})' for f in c['figures']] + ['']
    return '\n'.join(L)


METHODOLOGY = r"""# GED methodology

## Graph representation
Each diagram becomes a directed attributed multigraph.
Nodes: start, stop (stop/end), terminate (kill/detach), action (label), decision (condition
label; if/elseif/while/switch/repeat-while), merge (endif/endswitch/end merge, only when at least
two flows converge), loop_entry (repeat), fork, join (end fork/end split), connector (goto/label/
connector circles). Edges: control flows labelled with branch guards (then/else/is/not/case labels)
and arrow labels. `elseif` chains are cascaded decisions; `while` has a back edge to its decision;
`repeat` has a back edge from its repeat-while decision to the loop entry (through the `backward`
action if present); `break` leaves the innermost loop. Unclosed structures are implicitly closed at
the end of the diagram (as PlantUML does), orphan closers are ignored; both are logged as warnings.
Presentation (notes, titles, legends, styles, skinparams, colours) is ignored; swimlanes are stored
as node attributes but carry no cost. Lexical failures (unterminated activity/note/comment/condition,
unresolved preprocessing, legacy syntax, missing or multiple blocks) mean no graph can be built.

## Edit costs
Node insertion/deletion = 1; substitution = 1 if types differ, else 0 (structural variant) or the label
distance for action/decision/connector nodes (label-aware variants). Edge insertion/deletion = 1;
substitution = 0 (structural) or the guard-label distance; parallel edges are matched by minimum-cost
assignment. Label distance (primary, `full`): 1 − Dice coefficient of stemmed content-word sets (stop-words
removed). Sensitivity (`full_char`): 1 − mean of SequenceMatcher ratios in both directions. Both are
lexical, not semantic. Normalised similarity = 1 − GED / (|V1| + |V2| + |E1| + |E2|) ∈ [0, 1].

## Computing GED
1. Upper bounds: candidate edit paths from the BRANCH assignment, the node-cost assignment, a
   Needleman–Wunsch alignment of the node sequences and random starts, each refined by IPFP on the
   quadratic-assignment formulation f(X) = <C, X> − 2<A1, X A2 Xᵀ> (Bougleux et al., 2017). Every
   candidate is scored exactly under every variant (shared pool), so struct ≤ label-aware always holds.
2. Lower bounds: BRANCH (Blumenthal & Gamper, 2018) and node-assignment + |E1 − E2|.
3. Exact solution: mixed-integer program (F2 formulation, Lerouge et al., 2017, for directed multigraphs)
   solved by HiGHS with a time limit; the incumbent joins the pool and the dual bound tightens the
   lower bound. Structural lower bounds are rounded up to integers.
4. Identity: zero cost certifies identity; otherwise VF2 isomorphism decides when the lower bound is 0.
A pair is *certified* when upper and lower bound coincide (up to HiGHS' relative MIP gap of 1e-4);
then the reported value is the exact GED.
Optional validation recomputes the structural GED of small pairs with NetworkX A*.

## Chance correction
For each model × temperature, K different-story pairs (run 1 of story a vs run 2 of story b, a ≠ b; the
same story pairs for every model) give a baseline similarity b. Chance-corrected similarity =
(s − b) / (1 − b). AUC = P(same-story s > different-story s), ties counted ½.

## Outcomes and inference
Primary: chance-corrected structural and label-aware similarity. Secondary: raw similarities and exact
identity rates. Parse failures: similarity 0 (worst case) in the primary analysis, excluded in sensitivity.
CIs: story-cluster percentile bootstrap. Matched Friedman / Wilcoxon (Pratt) tests on story-level means
in three families (models pooled, models within temperature, temperatures within model), Holm-adjusted
within family, with Kendall's W and matched rank-biserial r. GEE (Gaussian, identity link,
exchangeable, robust SEs, story clusters, sum-to-zero coding) for model, temperature and their
interaction, with and without log(graph size).
Sensitivity: failures excluded; lower-bound (optimistic) distances; character label costs; certified pairs.
"""


# ---------------------------------------------------------------------------
# 8. Self-test
# ---------------------------------------------------------------------------

def self_test():
    def P(body):
        g, err, w, _ = parse_diagram('@startuml\nstart\n' + body + '\nstop\n@enduml')
        assert g is not None, (body, err)
        return g, w

    g, _ = P('if (a) then (yes)\n:x;\nelseif (b) then (y2)\n:y;\nelse (no)\n:z;\nendif')
    assert g.types.count('decision') == 2 and g.types.count('merge') == 1
    assert sorted(l for _, _, l in g.edges if l) == ['no', 'y2', 'yes']
    g, _ = P('if (a) then (yes)\n:x;\nendif')
    assert g.types.count('merge') == 1 and len([e for e in g.edges if e[1] == g.types.index('merge')]) == 2
    g, _ = P('if (a) then (yes)\nstop\nendif\n:x;')
    assert 'merge' not in g.types
    g1, _ = P('if (a) then (y)\n:x;\nend if\nwhile (w)\n:q;\nend while')
    g2, _ = P('if (a) then (y)\n:x;\nendif\nwhile (w)\n:q;\nendwhile')
    assert compare(g1, g2)['full']['ged'] == 0
    g, _ = P('repeat :Init;\n:x;\nbackward :Back;\nrepeat while (more?) is (yes) not (no)')
    li = g.types.index('loop_entry')
    assert any(v == li for _, v, _ in g.edges) and 'back' in g.labels
    g, _ = P('switch (s)\ncase (a)\n:p;\ncase (b)\n:q;\nendswitch')
    d = g.types.index('decision')
    assert sorted(l for u, _, l in g.edges if u == d) == ['a', 'b']
    g, _ = P('fork\n:a;\nfork again\n:b;\nend fork')
    assert g.types.count('fork') == 1 and g.types.count('join') == 1
    g, _ = P(':a;\n-[#red,dashed]-> retry;\n:b;')
    assert ('retry' in [l for _, _, l in g.edges])
    g, w = P('if (a) then (y)\n:x;')
    assert 'IMPLICIT_CLOSE_IF' in w
    g, _ = P(':label with if (x) then\nendif;\nnote right\nif (n)\nend note')
    assert 'decision' not in g.types
    g, _ = P('label L1\n:a;\ngoto L1')
    assert g.types.count('connector') == 1
    assert parse_diagram('```plantuml\n@startuml\nstart\n:a;\n@enduml\n```')[0] is not None
    for bad in ('@startuml\n:unterminated\n@enduml', '@startuml\n!include x\n@enduml', 'no diagram'):
        assert parse_diagram(bad)[0] is None
    assert abs(token_distance('Display error message', 'Show the error messages') - (1 - 4 / 6)) < 1e-12
    assert token_distance('Validate request', 'Validating requests') == 0.0
    assert token_distance('Send emails', 'send email') == 0.0
    # Permuted copy: identity must be found.
    g, _ = P('if (a) then (yes)\n:x;\nelse (no)\n:y;\nendif')
    perm = list(reversed(range(g.n)))
    inv = {old: new for new, old in enumerate(perm)}
    h = Graph()
    for j in perm:
        h.add(g.types[j], g.labels[j])
    for u, v, l in g.edges:
        h.edges.append((inv[u], inv[v], l))
    r = compare(g, h)
    assert all(r[v]['ged'] == 0 and r[v]['identity'] == 'identical' for v in VARIANTS)
    # MILP and bounds versus brute force on small random multigraphs (all variants).
    from itertools import permutations
    rng = np.random.default_rng(7)
    kinds, words = ['action', 'decision', 'merge'], ['send mail', 'check stock', 'approve', 'reject order']
    for trial in range(25):
        def rand_graph():
            x = Graph()
            for _ in range(int(rng.integers(2, 5))):
                x.add(kinds[rng.integers(3)], words[rng.integers(4)])
            for _ in range(int(rng.integers(1, 6))):
                x.edges.append((int(rng.integers(x.n)), int(rng.integers(x.n)), ['', 'yes', 'no'][rng.integers(3)]))
            return x
        a, b = rand_graph(), rand_graph()
        A, B = Prepared(a), Prepared(b)
        res = compare(a, b, seed=trial)
        for v in VARIANTS:
            NC = node_cost_matrix(A, B, v)
            best = np.inf
            for k in range(0, min(a.n, b.n) + 1):
                for rows in combinations(range(a.n), k):
                    for cols in permutations(range(b.n), k):
                        mp = [-1] * a.n
                        for i, j in zip(rows, cols):
                            mp[i] = j
                        best = min(best, exact_cost(A, B, tuple(mp), v, NC))
            assert res[v]['ged_lb'] - 1e-6 <= best <= res[v]['ged'] + 1e-6, (v, res[v], best)
            assert abs(res[v]['ged'] - best) < 1e-6, ('upper bound not optimal', v, res[v], best)
    assert np.allclose(holm([.01, .02, .03]), [.03, .04, .04])
    assert auc([1, 1], [0, 0]) == 1.0 and auc([0.5], [0.5]) == 0.5
    print('Self-tests passed')


# ---------------------------------------------------------------------------
# 9. Main pipeline
# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--input', action='append', help='MODEL=WORKBOOK (repeat for each model)')
    ap.add_argument('--sheet', default='auto')
    ap.add_argument('--output', default='ged_results')
    ap.add_argument('--jobs', type=int, default=1, help='Parallel worker processes')
    ap.add_argument('--time-limit', type=float, default=10.0, help='MILP seconds per pair and variant')
    ap.add_argument('--milp-variants', default='struct,full', help='Variants solved exactly by MILP')
    ap.add_argument('--restarts', type=int, default=5, help='Random IPFP restarts per variant')
    ap.add_argument('--maxit', type=int, default=50, help='IPFP iterations per start')
    ap.add_argument('--baseline-pairs', type=int, default=100, help='Different-story pairs per model x temperature')
    ap.add_argument('--baseline-time-limit', type=float, default=3.0,
                    help='MILP seconds for baseline pairs (0 = upper bounds from IPFP only)')
    ap.add_argument('--validate-exact', type=int, default=60, help='Pairs re-checked with NetworkX exact A*')
    ap.add_argument('--validate-timeout', type=float, default=20.0)
    ap.add_argument('--audit-sample', type=int, default=20, help='Diagrams exported as source + DOT for manual audit')
    ap.add_argument('--bootstrap', type=int, default=2000)
    ap.add_argument('--seed', type=int, default=2026)
    ap.add_argument('--no-figures', action='store_true')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return
    if not args.input:
        ap.error('Supply at least one --input MODEL=WORKBOOK')
    books = []
    for x in args.input:
        if '=' not in x:
            ap.error(f'--input must be MODEL=WORKBOOK, got {x!r}')
        mname, path = x.split('=', 1)
        books.append((mname.strip(), Path(path)))
    models = [mname for mname, _ in books]
    if any(not mname for mname in models) or len(set(models)) != len(models):
        ap.error('Model labels must be non-empty and unique')
    milp_variants = tuple(v.strip() for v in args.milp_variants.split(',') if v.strip())
    if any(v not in VARIANTS for v in milp_variants):
        ap.error(f'--milp-variants must be a subset of {VARIANTS}')
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(args.seed)

    # -- parse ------------------------------------------------------------------
    d = pd.concat([load_book(p, mname, args.sheet) for mname, p in books], ignore_index=True)
    sets = [set(d[d.model == mname].story_id) for mname in models]
    if any(s != sets[0] for s in sets[1:]):
        raise ValueError('Workbooks contain different story sets')
    graphs = {}
    recs = []
    for r in d.itertuples():
        g, err, warn, notes = parse_diagram(r.source)
        graphs[(r.model, r.story_id, r.temperature, r.run)] = g
        recs.append(dict(parse_ok=g is not None, error=err, warnings=warn, extraction_notes=notes,
                         nodes=g.n if g else np.nan, edges=g.m if g else np.nan,
                         **{f'n_{t}': (g.types.count(t) if g else np.nan) for t in
                            ('action', 'decision', 'merge', 'loop_entry', 'fork', 'join', 'stop',
                             'terminate', 'connector')}))
    d = pd.concat([d, pd.DataFrame(recs)], axis=1)
    with (out / 'parsed_graphs.jsonl').open('w', encoding='utf-8') as f:
        for (mname, sid, t, run), g in graphs.items():
            f.write(json.dumps(dict(model=mname, story_id=sid, temperature=t, run=run,
                                    graph=g.to_json() if g else None), ensure_ascii=False) + '\n')
    if args.audit_sample:
        audit = out / 'audit'
        audit.mkdir(exist_ok=True)
        ok_rows = d[d.parse_ok]
        for r in ok_rows.sample(min(args.audit_sample, len(ok_rows)), random_state=args.seed).itertuples():
            stem_ = f'{r.model}_{r.story_id}_{r.temperature.replace(" ", "")}_run{r.run}'
            (audit / f'{stem_}.puml').write_text(str(r.source), encoding='utf-8')
            (audit / f'{stem_}.dot').write_text(graphs[(r.model, r.story_id, r.temperature, r.run)]
                                                .to_dot(r.story), encoding='utf-8')

    # -- score same-story pairs -------------------------------------------------------
    opts = dict(restarts=args.restarts, maxit=args.maxit, milp_variants=milp_variants,
                time_limit=args.time_limit)
    keys = sorted({(r.model, r.story_id, r.temperature) for r in d.itertuples()})
    jobs, failed = [], []
    for key in keys:
        g, h = graphs[key + (1,)], graphs[key + (2,)]
        if g is None or h is None:
            failed.append(key)
        else:
            jobs.append((key, g, h, opts))
    print(f'Scoring {len(jobs)} run pairs ({len(failed)} with a parse failure) ...', flush=True)
    tag = hashlib.sha256(json.dumps([VERSION, opts], sort_keys=True, default=str).encode()).hexdigest()[:10]
    scored = run_jobs(jobs, args.jobs, 'pairs', out / f'cache_pairs_{tag}.jsonl')
    key_cols = ['model', 'story_id', 'temperature']
    pairs = pd.DataFrame([flatten(key_cols, k, r, s) for k, r, s in scored] +
                         [dict(zip(key_cols, k), parse_failure=True) for k in failed])
    pairs['parse_failure'] = pairs.get('parse_failure', False)
    pairs['parse_failure'] = pairs['parse_failure'].fillna(False).astype(bool)

    # -- chance baselines -------------------------------------------------------------------
    stories = sorted(d.story_id.unique())
    base_pairs = set()
    while len(base_pairs) < min(args.baseline_pairs, len(stories) * (len(stories) - 1)):
        a, b = rng.choice(len(stories), 2, replace=False)
        base_pairs.add((stories[a], stories[b]))
    base_pairs = sorted(base_pairs)
    bopts = dict(opts, time_limit=args.baseline_time_limit,
                 milp_variants=milp_variants if args.baseline_time_limit > 0 else ())
    bjobs = []
    for mname in models:
        for t in TEMPS:
            for a, b in base_pairs:
                g, h = graphs[(mname, a, t, 1)], graphs[(mname, b, t, 2)]
                if g is not None and h is not None:
                    bjobs.append(((mname, t, a, b), g, h, bopts))
    print(f'Scoring {len(bjobs)} different-story baseline pairs ...', flush=True)
    btag = hashlib.sha256(json.dumps([VERSION, bopts, args.seed], sort_keys=True, default=str).encode()).hexdigest()[:10]
    bscored = run_jobs(bjobs, args.jobs, 'baseline', out / f'cache_baseline_{btag}.jsonl')
    base_df = pd.DataFrame([flatten(['model', 'temperature', 'story_a', 'story_b'], k, r, s)
                            for k, r, s in bscored])
    baselines = []
    for (mname, t), g in base_df.groupby(['model', 'temperature']):
        same = pairs[(pairs.model == mname) & (pairs.temperature == t) & ~pairs.parse_failure]
        for v in VARIANTS:
            baselines.append(dict(model=mname, temperature=t, variant=v, n_pairs=len(g),
                                  baseline=g[f'sim_{v}'].mean(), baseline_lb=g[f'sim_lb_{v}'].mean(),
                                  certified_share=g[f'certified_{v}'].mean(),
                                  auc=auc(same[f'sim_{v}'], g[f'sim_{v}'])))
    baselines = pd.DataFrame(baselines)

    # -- outcomes ---------------------------------------------------------------------------
    bl = baselines.set_index(['model', 'temperature', 'variant'])
    for v in VARIANTS:
        b = np.array([bl.loc[(r.model, r.temperature, v), 'baseline'] for r in pairs.itertuples()])
        blb = np.array([bl.loc[(r.model, r.temperature, v), 'baseline_lb'] for r in pairs.itertuples()])
        sim = pairs[f'sim_{v}'] if f'sim_{v}' in pairs else pd.Series(np.nan, index=pairs.index)
        pairs[f'sim_{v}_sens'] = sim.where(~pairs.parse_failure)
        pairs[f'sim_{v}'] = sim.where(~pairs.parse_failure, 0.0)
        pairs[f'cc_{v}'] = (pairs[f'sim_{v}'] - b) / (1 - b)
        pairs[f'cc_{v}_sens'] = (pairs[f'sim_{v}_sens'] - b) / (1 - b)
        pairs[f'cc_lb_{v}'] = (pairs[f'sim_lb_{v}'] - blb) / (1 - blb)
        pairs[f'identical_{v}'] = (pairs[f'identity_{v}'] == 'identical').astype(float)
        pairs[f'cc_cert_{v}'] = pairs[f'cc_{v}'].where(pairs[f'certified_{v}'] == True)
    pairs['denom'] = pairs['denom'].fillna(pairs.groupby('model')['denom'].transform('median'))

    # -- GED quality and validation ----------------------------------------------------------
    quality = []
    ok = pairs[~pairs.parse_failure]
    for mname in models:
        s = ok[ok.model == mname]
        row = dict(model=mname, pairs=len(s), median_nodes=float(np.median(s.denom)))
        for v in ('struct', 'full'):
            row[f'certified_{v}'] = float(s[f'certified_{v}'].mean())
            row[f'mean_gap_{v}'] = float((s[f'ged_{v}'] - s[f'ged_lb_{v}']).mean())
            row[f'milp_timeouts_{v}'] = int((s[f'milp_{v}'] == 'time_limit').sum())
        row['median_seconds'] = float(s.seconds.median())
        quality.append(row)
    quality = pd.DataFrame(quality)
    validation = None
    if args.validate_exact:
        small = ok[ok.denom <= 60].copy()
        per = max(1, args.validate_exact // len(models))
        sample = pd.concat([g.sample(min(per, len(g)), random_state=args.seed) for _, g in small.groupby('model')])
        vrows = []
        print(f'Validating {len(sample)} pairs against NetworkX exact GED ...', flush=True)
        for r in sample.itertuples():
            g, h = graphs[(r.model, r.story_id, r.temperature, 1)], graphs[(r.model, r.story_id, r.temperature, 2)]
            ex, proven = exact_ged_struct(g, h, args.validate_timeout)
            if proven:
                vrows.append(dict(model=r.model, story_id=r.story_id, temperature=r.temperature,
                                  exact=ex, reported=r.ged_struct, lower=r.ged_lb_struct,
                                  abs_error=abs(r.ged_struct - ex), lb_valid=r.ged_lb_struct <= ex + 1e-9))
        validation = pd.DataFrame(vrows)
        validation.to_csv(out / 'validation_exact.csv', index=False)

    # -- statistics ----------------------------------------------------------------------------
    story_index = {s: i for i, s in enumerate(stories)}
    W = rng.multinomial(len(stories), np.full(len(stories), 1 / len(stories)), size=args.bootstrap)
    metrics = [f'{p}_{v}' for v in VARIANTS for p in ('cc', 'sim', 'identical', 'cc_lb', 'cc_cert')] + \
              [f'cc_{v}_sens' for v in VARIANTS] + ['certified_struct', 'certified_full']
    for col in ('certified_struct', 'certified_full'):
        pairs[col] = pairs[col].astype(float)
    desc = []
    for metric in metrics:
        desc.append(cluster_bootstrap_means(pairs, metric, ['model', 'temperature'], story_index, W))
        desc.append(cluster_bootstrap_means(pairs, metric, ['model'], story_index, W).assign(temperature='all'))
    desc = pd.concat(desc, ignore_index=True)
    omni, pairwise = run_matched_tests(pairs, models, ['cc_struct', 'cc_full', 'sim_struct', 'sim_full'])
    gt, gc = [], []
    for outcome, label in (('cc_struct', 'primary'), ('cc_full', 'primary'), ('cc_full_char', 'sensitivity'),
                           ('cc_full_sens', 'sensitivity'), ('cc_lb_full', 'sensitivity')):
        t_, c_ = gee_models(pairs, outcome, label)
        gt.append(t_)
        gc.append(c_)
    gee_tests, gee_coefs = pd.concat(gt, ignore_index=True), pd.concat(gc, ignore_index=True)
    sens = pd.DataFrame({'model': models})
    sens_defs = [('cc_full', 'CC label-aware (primary)'), ('cc_full_sens', 'Failures excluded'),
                 ('cc_lb_full', 'Lower-bound distances'), ('cc_full_char', 'Character label costs'),
                 ('cc_cert_full', 'Certified pairs only'), ('cc_struct', 'CC struct (primary)'),
                 ('cc_lb_struct', 'CC struct, lower bounds')]
    for metric, name in sens_defs:
        s = desc[(desc.metric == metric) & (desc.temperature == 'all')].set_index('model').reindex(models)
        sens[name] = [ci_cell(r) for _, r in s.iterrows()]
    st = []
    for metric, _ in sens_defs:
        o, _ = matched_family(pairs, metric, 'model', models, 'sensitivity')
        st.append(o)
    sens_tests = pd.concat(st, ignore_index=True)[['metric', 'n_stories', 'chi2', 'df', 'p', 'kendalls_W']]

    # -- outputs --------------------------------------------------------------------------------
    parse_summary = d.groupby('model').agg(
        diagrams=('parse_ok', 'size'), parsed=('parse_ok', 'sum'),
        markdown_fenced=('extraction_notes', lambda s: int(s.str.contains('MARKDOWN_FENCE').sum())),
        with_warnings=('warnings', lambda s: int((s != '').sum())),
        mean_nodes=('nodes', 'mean'), mean_edges=('edges', 'mean')).reindex(models).reset_index()
    failures = d[~d.parse_ok][['model', 'temperature', 'run', 'excel_row', 'error']]
    d.drop(columns=['source']).to_csv(out / 'diagrams.csv', index=False)
    pairs.to_csv(out / 'pairs.csv', index=False)
    base_df.to_csv(out / 'baseline_pairs.csv', index=False)
    baselines.to_csv(out / 'baselines.csv', index=False)
    quality.to_csv(out / 'ged_quality.csv', index=False)
    desc.to_csv(out / 'descriptives.csv', index=False)
    omni.to_csv(out / 'tests_omnibus.csv', index=False)
    pairwise.to_csv(out / 'tests_pairwise.csv', index=False)
    gee_tests.to_csv(out / 'gee_wald_tests.csv', index=False)
    gee_coefs.to_csv(out / 'gee_coefficients.csv', index=False)
    sens.to_csv(out / 'sensitivity.csv', index=False)
    (out / 'methodology.md').write_text(METHODOLOGY, encoding='utf-8')
    figures = [] if args.no_figures else make_figures(desc, baselines, models, out / 'figures')
    report = build_report(dict(pairs=pairs, desc=desc, models=models, books=books, parse_summary=parse_summary,
                               failures=failures, quality=quality, validation=validation, baselines=baselines,
                               omni=omni, pairwise=pairwise, gee_tests=gee_tests, sensitivity=sens,
                               sens_tests=sens_tests, figures=figures))
    (out / 'report.md').write_text(report, encoding='utf-8')
    import scipy
    import statsmodels
    import networkx
    meta = dict(version=VERSION, script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                inputs=[dict(model=mname, path=str(p.resolve()), sha256=hashlib.sha256(p.read_bytes()).hexdigest())
                        for mname, p in books],
                options=vars(args), n_pairs=len(pairs), n_baseline_pairs=len(base_df),
                versions=dict(python=platform.python_version(), numpy=np.__version__, pandas=pd.__version__,
                              scipy=scipy.__version__, statsmodels=statsmodels.__version__,
                              networkx=networkx.__version__))
    (out / 'run_metadata.json').write_text(json.dumps(meta, indent=2), encoding='utf-8')
    summary = desc[(desc.temperature == 'all') & desc.metric.isin(['cc_struct', 'cc_full', 'sim_struct'])]
    print(summary.pivot(index='model', columns='metric', values='mean').reindex(models).round(3).to_string())
    print(f'Report: {(out / "report.md").resolve()}')


if __name__ == '__main__':
    main()
