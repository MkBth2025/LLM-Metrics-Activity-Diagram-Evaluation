#!/usr/bin/env python3
"""Decision-Merge Consistency (DMC) analysis of LLM-generated PlantUML activity diagrams.

DMC is assessed on two levels:

  1. Within-diagram structural consistency. Every decision structure (if/elseif/else,
     switch/case, while, repeat) opens a decision node and must be closed by its own
     merge in correct nesting order, with valid branch order and a merge that is not
     dead (unreachable while flow continues after it). See METHODOLOGY for the full
     violation taxonomy.

  2. Between-run reproducibility of the decision-merge structure. For each
     model x story x temperature, the two runs are compared on their decision-merge
     skeleton (normalised edit similarity), on decision-structure counts
     (Krippendorff's interval alpha) and on agreement in DMC consistency.

Statistical inference uses story-clustered bootstrap confidence intervals, matched
Friedman / Wilcoxon signed-rank tests on story-level aggregates (Holm-adjusted within
pre-defined families, with Kendall's W and matched rank-biserial effect sizes), and
GEE models (story clusters, exchangeable working correlation, robust SEs) that test
model, temperature and model x temperature effects with and without adjustment for
diagram size. Parse failures are treated as outcomes in the primary analysis and
excluded in a sensitivity analysis. If a PlantUML jar is supplied, every diagram is
also syntax-checked by PlantUML itself, which validates the scanner and provides a
renderability outcome.

Install:   pip install numpy pandas scipy statsmodels matplotlib openpyxl
Run:       python dmc_analysis.py --input GPT=UserStories_Chatgpt.xlsx \\
               --input Claude=UserStories_Claude.xlsx ... [--plantuml-jar plantuml.jar]
Self-test: python dmc_analysis.py --self-test
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import subprocess
import sys
import warnings
from dataclasses import dataclass, field
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

VERSION = 'DMC-3.0'
TEMPS = ('T 0.0', 'T 0.5', 'T 1.0')
DECISION_KINDS = ('if', 'switch', 'while', 'repeat')
CONCURRENCY_KINDS = ('fork', 'split')
VIOLATIONS = ('unclosed', 'misnested', 'orphan_closer', 'orphan_branch',
              'branch_order', 'dead_merge')
ACTION_END_CHARS = set(';|<>/\\]}')
BLOCK_KEYWORDS = ('title', 'header', 'footer', 'caption', 'legend')
ALLOWED_DIRECTIVES = ('theme', 'pragma')


# ---------------------------------------------------------------------------
# 1. Extraction of the UML block from a workbook cell
# ---------------------------------------------------------------------------

def extract_block(text):
    """Return (block_lines, errors, notes). block_lines include the delimiters.

    Markdown fences and prose outside the single @startuml..@enduml block are
    recorded as notes (data-quality information) and otherwise ignored.
    """
    errors, notes = [], []
    if not isinstance(text, str) or not text.strip():
        return None, ['MISSING_DIAGRAM'], notes
    lines = text.splitlines()
    starts = [i for i, l in enumerate(lines) if re.match(r'^\s*@startuml\b', l, re.I)]
    ends = [i for i, l in enumerate(lines) if re.match(r'^\s*@enduml\b', l, re.I)]
    if not starts:
        return None, ['NO_STARTUML'], notes
    if len(starts) > 1:
        errors.append('MULTIPLE_UML_BLOCKS')
    s = starts[0]
    after = [e for e in ends if e > s]
    if not after:
        return None, errors + ['NO_ENDUML'], notes
    e = after[0]
    outside = [l.strip() for l in lines[:s] + lines[e + 1:] if l.strip()]
    if any(l.startswith('```') for l in outside):
        notes.append('MARKDOWN_FENCE')
    if any(not l.startswith('```') for l in outside):
        notes.append('PROSE_OUTSIDE_BLOCK')
    return lines[s:e + 1], errors, notes


# ---------------------------------------------------------------------------
# 2. Structural parser
# ---------------------------------------------------------------------------

@dataclass
class Frame:
    kind: str                      # root | if | switch | while | repeat | fork | split
    line: int
    branches: list = field(default_factory=list)   # per branch: terminated?
    has_else: bool = False
    n_elif: int = 0
    n_case: int = 0
    order_violation: bool = False
    had_break: bool = False
    pending_dead: dict | None = None   # structure whose merge has in-degree 0


class LexicalError(Exception):
    pass


class DiagramParser:
    """Line-oriented PlantUML activity parser focused on control structure.

    Activity labels, arrow labels, notes, comments, titles, styles and swimlane
    names are consumed as opaque text, so control words inside them never create
    structure. Only constructs that change the decision-merge structure are
    interpreted; everything else is metadata.
    """

    def __init__(self, block_lines):
        self.lines = block_lines[1:-1]          # body only
        self.i = 0
        self.errors, self.warnings = [], []
        self.stack = [Frame('root', 0, [False])]
        self.structures = []                   # one record per decision structure
        self.concurrency = []                  # one record per fork/split
        self.skeleton = []
        self.orphan_closers = 0
        self.orphan_branches = 0
        self.unreachable_statements = 0
        self.redundant_terminators = 0

    # -- helpers ------------------------------------------------------------
    def ln(self):
        return self.i + 2                       # 1-based within block (@startuml = 1)

    def warn(self, code):
        self.warnings.append(f'{code}:{self.ln()}')

    def fail(self, code):
        raise LexicalError(f'{code}:{self.ln()}')

    def next_line(self):
        self.i += 1
        if self.i >= len(self.lines):
            return None
        return self.lines[self.i]

    def read_parens(self, s):
        """Read a balanced (...) group, possibly spanning lines. Returns remainder."""
        s = s.lstrip()
        if not s.startswith('('):
            self.fail('MISSING_CONDITION_PARENTHESES')
        depth, quoted = 0, False
        while True:
            for k, c in enumerate(s):
                if c == '"':
                    quoted = not quoted
                elif not quoted and c == '(':
                    depth += 1
                elif not quoted and c == ')':
                    depth -= 1
                    if depth == 0:
                        return s[k + 1:].strip()
            nxt = self.next_line()
            if nxt is None:
                self.fail('UNTERMINATED_CONDITION')
            s = nxt

    def skip_labels(self, s, words=('then', 'is', 'equals', 'not')):
        """Consume guard/label syntax after a control header."""
        while True:
            m = re.match(r'^(%s)\b\s*' % '|'.join(words), s, re.I)
            if not m:
                return s
            s = s[m.end():]
            if s.startswith('('):
                s = self.read_parens(s)

    def read_action(self, s):
        """s starts after the ':'. Returns text after the terminator (may be '')."""
        while True:
            p = 0
            while p < len(s):
                ent = re.match(r'&(?:#\d+|#x[0-9a-f]+|[a-z][a-z0-9]*);', s[p:], re.I)
                if ent:
                    p += ent.end()
                    continue
                if s[p] == ';':
                    return s[p + 1:].strip()
                p += 1
            stripped = s.rstrip()
            if stripped and stripped[-1] in ACTION_END_CHARS:
                return ''
            nxt = self.next_line()
            if nxt is None:
                self.fail('UNTERMINATED_ACTIVITY')
            s = nxt

    def skip_block(self, end_pattern, code):
        while True:
            nxt = self.next_line()
            if nxt is None:
                self.fail(code)
            if re.match(end_pattern, nxt.strip(), re.I):
                return

    # -- flow bookkeeping ---------------------------------------------------
    def executable(self):
        """Called before every action or structure opener."""
        f = self.stack[-1]
        if not f.branches:                      # e.g. statements before first case
            f.branches.append(False)
        if f.branches[-1]:
            self.unreachable_statements += 1
            if f.pending_dead is not None:
                f.pending_dead['dead_merge'] = True
                self.warn('DEAD_MERGE')
            else:
                self.warn('UNREACHABLE_STATEMENT')
            f.branches[-1] = False
        f.pending_dead = None

    def terminate(self, is_break=False):
        f = self.stack[-1]
        if not f.branches:
            f.branches.append(False)
        if f.branches[-1] and f.pending_dead is None:
            self.redundant_terminators += 1
        f.branches[-1] = True
        f.pending_dead = None
        if is_break:
            for g in reversed(self.stack):
                if g.kind in ('while', 'repeat'):
                    g.had_break = True
                    break
            else:
                self.warn('BREAK_OUTSIDE_LOOP')

    def open(self, kind, token):
        self.executable()
        branches = [] if kind == 'switch' else [False]
        self.stack.append(Frame(kind, self.ln(), branches))
        self.skeleton.append(token)

    def finalize(self, f, how):
        """how: closed | misnested | unclosed."""
        parent = self.stack[-1] if self.stack else None
        if f.kind in DECISION_KINDS:
            rec = dict(kind=f.kind, line=f.line, how=how, n_elif=f.n_elif,
                       has_else=f.has_else, n_case=f.n_case,
                       branch_order_violation=f.order_violation,
                       merge_in_degree=np.nan, dead_merge=False,
                       decision_nodes=1 + f.n_elif)
            terminated_after = False
            if how == 'closed':
                live = sum(not t for t in f.branches)
                if f.kind == 'if':
                    indeg = live + (0 if f.has_else else 1)
                    terminated_after = indeg == 0
                elif f.kind == 'switch':
                    indeg = live
                    terminated_after = indeg == 0
                    if f.n_case == 0:
                        rec['branch_order_violation'] = True
                elif f.kind == 'while':
                    indeg = 1 + int(not f.branches[0])
                else:                                    # repeat
                    indeg = 1 + int(not f.branches[0])
                    terminated_after = f.branches[0] and not f.had_break
                rec['merge_in_degree'] = indeg
            self.structures.append(rec)
            if parent is not None and terminated_after:
                if not parent.branches:
                    parent.branches.append(False)
                parent.branches[-1] = True
                parent.pending_dead = rec
        elif f.kind in CONCURRENCY_KINDS:
            self.concurrency.append(dict(kind=f.kind, line=f.line, how=how))
            if parent is not None and how == 'closed' and f.branches and all(f.branches):
                parent.branches[-1] = True

    def close(self, target, token):
        self.skeleton.append(token)
        idx = next((j for j in range(len(self.stack) - 1, 0, -1)
                    if self.stack[j].kind == target), None)
        if idx is None:
            self.orphan_closers += 1
            self.warn('ORPHAN_CLOSER_' + token)
            return
        while len(self.stack) - 1 > idx:
            inner = self.stack.pop()
            self.warn('MISNESTED_' + inner.kind.upper())
            self.finalize(inner, 'misnested')
        f = self.stack.pop()
        self.finalize(f, 'closed')

    def branch(self, target, token, kind):
        """kind: elif | else | case | again."""
        self.skeleton.append(token)
        idx = next((j for j in range(len(self.stack) - 1, 0, -1)
                    if self.stack[j].kind == target), None)
        if idx is None:
            self.orphan_branches += 1
            self.warn('ORPHAN_BRANCH_' + token)
            return
        while len(self.stack) - 1 > idx:
            inner = self.stack.pop()
            self.warn('MISNESTED_' + inner.kind.upper())
            self.finalize(inner, 'misnested')
        f = self.stack[-1]
        if kind == 'elif':
            if f.has_else:
                f.order_violation = True
                self.warn('ELSEIF_AFTER_ELSE')
            f.n_elif += 1
        elif kind == 'else':
            if f.has_else:
                f.order_violation = True
                self.warn('DUPLICATE_ELSE')
            f.has_else = True
        elif kind == 'case':
            f.n_case += 1
        f.branches.append(False)
        f.pending_dead = None

    # -- statement dispatcher -------------------------------------------------
    def statement(self, s):
        """Process one statement; return an inline tail to process, or None."""
        low = s.lower()
        # 'Alias: :activity;' prefix -> the activity itself is processed.
        m = re.match(r'^[\w.-]+:\s*(?=:)', s)
        if m:
            self.warn('ACTIVITY_ALIAS_PREFIX')
            return s[m.end():]
        # 'back to :X;' is a jump (not a decision construct); its target is opaque.
        m = re.match(r'^back\s*to\b\s*', low)
        if m:
            self.warn('JUMP_OR_CONNECTOR_STRUCTURE_UNVERIFIED')
            rest = s[m.end():]
            if rest.startswith(':'):
                self.read_action(rest[1:])
            return None
        # Actions (optionally coloured) are opaque text.
        m = re.match(r'^(#[^\s:]*\s*)?:', s)
        if m:
            self.executable()
            rest = self.read_action(s[m.end():])
            if rest and (rest.startswith(':') or re.match(
                    r'^(if|else|elseif|endif|end|while|endwhile|repeat|switch|case|fork|'
                    r'split|stop|kill|detach|break)\b', rest, re.I)):
                return rest
            if rest:
                self.warn('ACTION_SUFFIX_IGNORED')
            return None
        # Arrows and their labels.
        if re.match(r'^-[-.]*(\[[^\]]*\])?[-.]*(left|right|up|down)?[-.]*>', low) or low.startswith('<-'):
            return None
        # Swimlanes (presentation); an inline statement may follow.
        m = re.match(r'^\|[^|]*\|(?:[^|]*\|)?', s)
        if m:
            rest = s[m.end():].strip()
            return rest or None
        # Legacy (pre-beta) activity syntax cannot be read structurally.
        if s.startswith('(*)'):
            self.fail('LEGACY_ACTIVITY_SYNTAX')
        # Decision structure openers.
        m = re.match(r'^(else\s*if)\s*(?=\()', low)
        if m:
            rest = self.read_parens(s[m.end():])
            self.branch('if', 'ELIF', 'elif')
            return self.inline_tail(self.skip_labels(rest))
        m = re.match(r'^(if|while|switch|case)\s*(?=\()', low)
        if m:
            word = m.group(1)
            rest = self.read_parens(s[m.end():])
            if word == 'case':
                self.branch('switch', 'CASE', 'case')
            else:
                self.open(word, word.upper())
            return self.inline_tail(self.skip_labels(rest))
        if re.match(r'^(if|while|switch|else\s*if)\b', low):
            self.fail('MISSING_CONDITION_PARENTHESES')
        m = re.match(r'^repeat\s*while\b', low)
        if m:
            rest = s[m.end():].strip()
            if rest.startswith('('):
                rest = self.read_parens(rest)
            self.close('repeat', 'REPEATWHILE')
            return self.inline_tail(self.skip_labels(rest))
        m = re.match(r'^repeat\b', low)
        if m:
            self.open('repeat', 'REPEAT')
            return s[m.end():].strip() or None
        # Closers.
        for pattern, target, token, alias_ok in (
                (r'^end\s*if\b', 'if', 'ENDIF', True),
                (r'^endswitch\b', 'switch', 'ENDSWITCH', True),
                (r'^end\s+switch\b', 'switch', 'ENDSWITCH', False),
                (r'^end\s*while\b', 'while', 'ENDWHILE', True),
                (r'^end\s*fork\b', 'fork', None, True),
                (r'^end\s*merge\b', 'fork', None, True),
                (r'^end\s*split\b', 'split', None, True)):
            m = re.match(pattern, low)
            if m:
                if not alias_ok:
                    self.warn('NONSTANDARD_CLOSER_ALIAS')
                if token is None:
                    self.close_concurrency(target)
                else:
                    self.close(target, token)
                rest = s[m.end():].strip()
                if rest.startswith('('):
                    rest = self.read_parens(rest)
                return self.inline_tail(rest)
        if re.match(r'^else\b', low):
            rest = s[4:].strip()
            if rest.startswith('('):
                rest = self.read_parens(rest)
            self.branch('if', 'ELSE', 'else')
            return self.inline_tail(rest)
        # Concurrency (not decisions, but tracked so that nesting is correct).
        m = re.match(r'^(fork|split)\s+again\b', low)
        if m:
            target = m.group(1)
            idx = next((j for j in range(len(self.stack) - 1, 0, -1)
                        if self.stack[j].kind == target), None)
            if idx is None:
                self.warn('ORPHAN_CONCURRENCY_BRANCH')
            else:
                while len(self.stack) - 1 > idx:
                    inner = self.stack.pop()
                    self.warn('MISNESTED_' + inner.kind.upper())
                    self.finalize(inner, 'misnested')
                self.stack[-1].branches.append(False)
                self.stack[-1].pending_dead = None
            return s[m.end():].strip() or None
        m = re.match(r'^(fork|split)\b', low)
        if m:
            self.executable()
            self.stack.append(Frame(m.group(1), self.ln(), [False]))
            return s[m.end():].strip() or None
        # Flow terminators.
        m = re.match(r'^(stop|end|kill|detach|break)\s*$', low)
        if m:
            self.terminate(is_break=m.group(1) == 'break')
            self.skeleton.append('TERM')
            return None
        if re.match(r'^start\s*$', low):
            f = self.stack[-1]
            f.branches[-1:] = [False]
            f.pending_dead = None
            return None
        # Opaque / presentation statements.
        if re.match(r'^(floating\s+)?note\b', low):
            if ':' not in s:
                self.skip_block(r'^end\s*note\b', 'UNTERMINATED_NOTE')
            return None
        m = re.match(r'^(%s)\b' % '|'.join(BLOCK_KEYWORDS), low)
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
                    self.fail('UNTERMINATED_SKINPARAM')
                depth += nxt.count('{') - nxt.count('}')
            return None
        if re.match(r'^(hide|show|scale|autonumber|left to right|top to bottom)\b', low):
            return None
        if s.startswith('!'):
            if re.match(r'^!(%s)\b' % '|'.join(ALLOWED_DIRECTIVES), low):
                return None
            self.fail('UNRESOLVED_PREPROCESSOR')
        if re.match(r'^(partition|group|package|rectangle|card)\b', low):
            return s.split('{', 1)[1].strip() or None if '{' in s else None
        if s[0] in '{}':
            return s[1:].strip() or None
        if re.match(r'^backward\b', low):
            # 'backward' is the back path of a repeat loop; outside a repeat it is an
            # orphaned loop component (PlantUML: "Cannot find repeat").
            if not any(f.kind == 'repeat' for f in self.stack):
                self.orphan_branches += 1
                self.warn('ORPHAN_BRANCH_BACKWARD')
            rest = s[len('backward'):].strip()
            if rest.startswith(':'):
                self.read_action(rest[1:])
            return None
        if re.match(r'^(label|goto)\b', low) or re.match(r'^\([^)]*\)', s):
            self.warn('JUMP_OR_CONNECTOR_STRUCTURE_UNVERIFIED')
            return None
        self.warn('UNRECOGNIZED_STATEMENT')
        return None

    def inline_tail(self, rest):
        rest = (rest or '').strip()
        if not rest:
            return None
        self.warn('INLINE_CONTENT_AFTER_HEADER')
        return rest

    def close_concurrency(self, target):
        idx = next((j for j in range(len(self.stack) - 1, 0, -1)
                    if self.stack[j].kind == target), None)
        if idx is None:
            self.warn('ORPHAN_CONCURRENCY_CLOSER')
            return
        while len(self.stack) - 1 > idx:
            inner = self.stack.pop()
            self.warn('MISNESTED_' + inner.kind.upper())
            self.finalize(inner, 'misnested')
        self.finalize(self.stack.pop(), 'closed')

    # -- main loop ------------------------------------------------------------
    def run(self):
        in_comment = False
        tail = None
        while self.i < len(self.lines):
            s = (self.lines[self.i] if tail is None else tail).strip()
            tail = None
            if in_comment:
                p = s.find("'/")
                if p < 0:
                    self.i += 1
                    continue
                s = s[p + 2:].strip()
                in_comment = False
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
            raise LexicalError('UNTERMINATED_BLOCK_COMMENT:EOF')
        while len(self.stack) > 1:
            f = self.stack.pop()
            self.warnings.append(f'UNCLOSED_{f.kind.upper()}:{f.line}')
            self.finalize(f, 'unclosed')


def analyse_diagram(text):
    """Full within-diagram DMC analysis of one workbook cell."""
    block, errors, notes = extract_block(text)
    out = dict(parse_ok=False, extraction_notes=' | '.join(notes), errors='', warnings='',
               uml_block='\n'.join(block) if block else '', skeleton='')
    zero_keys = ['n_structures', 'n_if', 'n_switch', 'n_while', 'n_repeat', 'n_elif',
                 'n_else', 'n_case', 'decision_nodes', 'merge_nodes', 'n_well_formed',
                 'n_fork', 'n_split', 'n_concurrency_unbalanced', 'n_merge_redundant',
                 'n_merge_terminal', 'unreachable_statements', 'redundant_terminators',
                 'skeleton_len'] + [f'n_{v}' for v in VIOLATIONS]
    out.update(dict.fromkeys(zero_keys, 0))
    out.update(dmc_score=np.nan, dmc_consistent=False, has_decisions=False)
    if errors or block is None:
        out['errors'] = ' | '.join(errors)
        return out
    parser = DiagramParser(block)
    try:
        parser.run()
    except LexicalError as exc:
        out['errors'] = str(exc)
        out['warnings'] = ' | '.join(dict.fromkeys(parser.warnings))
        return out
    st = parser.structures
    kinds = [r['kind'] for r in st]
    closed = [r for r in st if r['how'] == 'closed']
    n_dead = sum(r['dead_merge'] for r in closed)
    n_order = sum(r['branch_order_violation'] for r in closed)
    well = [r for r in closed if not r['branch_order_violation'] and not r['dead_merge']]
    out.update(
        parse_ok=True,
        warnings=' | '.join(dict.fromkeys(parser.warnings)),
        n_structures=len(st), n_if=kinds.count('if'), n_switch=kinds.count('switch'),
        n_while=kinds.count('while'), n_repeat=kinds.count('repeat'),
        n_elif=sum(r['n_elif'] for r in st), n_else=sum(r['has_else'] for r in st),
        n_case=sum(r['n_case'] for r in st),
        decision_nodes=sum(r['decision_nodes'] for r in st), merge_nodes=len(closed),
        n_well_formed=len(well),
        n_unclosed=sum(r['how'] == 'unclosed' for r in st),
        n_misnested=sum(r['how'] == 'misnested' for r in st),
        n_orphan_closer=parser.orphan_closers, n_orphan_branch=parser.orphan_branches,
        n_branch_order=n_order, n_dead_merge=n_dead,
        n_merge_redundant=sum(r['kind'] in ('if', 'switch') and r['merge_in_degree'] == 1
                              for r in closed),
        n_merge_terminal=sum(r['merge_in_degree'] == 0 and not r['dead_merge'] for r in closed),
        n_fork=sum(c['kind'] == 'fork' for c in parser.concurrency),
        n_split=sum(c['kind'] == 'split' for c in parser.concurrency),
        n_concurrency_unbalanced=sum(c['how'] != 'closed' for c in parser.concurrency),
        unreachable_statements=parser.unreachable_statements,
        redundant_terminators=parser.redundant_terminators,
        skeleton=' '.join(parser.skeleton), skeleton_len=len(parser.skeleton))
    denom = len(st) + parser.orphan_closers + parser.orphan_branches
    out['has_decisions'] = denom > 0
    out['dmc_score'] = len(well) / denom if denom else np.nan
    out['dmc_consistent'] = all(out[f'n_{v}'] == 0 for v in VIOLATIONS)
    return out


# ---------------------------------------------------------------------------
# 3. Optional PlantUML syntax check (renderability; scanner validation)
# ---------------------------------------------------------------------------

SENTINEL = '@startmindmap\n* dmc_sentinel\n@endmindmap'


def _run_plantuml(blocks, jar, java):
    payload = '\n'.join(b + '\n' + SENTINEL for b in blocks) + '\n'
    proc = subprocess.run([java, '-Djava.awt.headless=true', '-jar', str(jar), '-syntax', '-pipe'],
                          input=payload.encode('utf-8'), capture_output=True, timeout=1800)
    lines = proc.stdout.decode('utf-8', 'replace').splitlines()
    segments, cur, k = [], [], 0
    while k < len(lines):
        if lines[k].strip() == 'MINDMAP' and k + 1 < len(lines) and lines[k + 1].strip() == 'MindMap':
            segments.append(cur)
            cur = []
            k += 2
            continue
        cur.append(lines[k].strip())
        k += 1
    return segments


def plantuml_check(blocks, jar, java='java', batch=250):
    """Return list of (renders_ok, message) aligned with blocks (None = not extracted)."""
    results = [None] * len(blocks)
    todo = [(i, b) for i, b in enumerate(blocks) if b]
    for i, b in enumerate(blocks):
        if not b:
            results[i] = (False, 'NOT_EXTRACTED')
    for start in range(0, len(todo), batch):
        chunk = todo[start:start + batch]
        segments = _run_plantuml([b for _, b in chunk], jar, java)
        if len(segments) != len(chunk):            # fall back to one call per diagram
            segments = [(_run_plantuml([b], jar, java) or [[]])[0] for _, b in chunk]
        for (i, _), seg in zip(chunk, segments):
            if not seg:
                results[i] = (False, 'NO_PLANTUML_OUTPUT')
            elif seg[0] == 'ERROR':
                results[i] = (False, 'line ' + ' '.join(seg[1:]))
            else:
                results[i] = (True, seg[0])
    return results


# ---------------------------------------------------------------------------
# 4. Data loading and pairing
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
        raise ValueError(f'{path}: expected an even, non-zero number of rows, got {len(df)}')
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
                cell = df.iloc[ix][t]
                rec = dict(model=model, story_id=sid, story=s1, temperature=t, run=run,
                           excel_row=ix + 2, sheet=sheet,
                           cell_sha256=hashlib.sha256(str(cell).encode('utf-8')).hexdigest())
                rec.update(analyse_diagram(cell))
                rows.append(rec)
    return pd.DataFrame(rows)


def levenshtein(a, b):
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def skeleton_similarity(a, b):
    a, b = a.split(), b.split()
    if not a and not b:
        return 1.0
    return 1.0 - levenshtein(a, b) / max(len(a), len(b))


def make_pairs(diagrams):
    records = []
    for (model, sid, temp), g in diagrams.groupby(['model', 'story_id', 'temperature'], sort=False):
        if len(g) != 2 or set(g.run) != {1, 2}:
            raise ValueError(f'Invalid run pair: {model} {sid} {temp}')
        r1, r2 = g[g.run == 1].iloc[0], g[g.run == 2].iloc[0]
        both_ok = bool(r1.parse_ok and r2.parse_ok)
        sim = skeleton_similarity(r1.skeleton, r2.skeleton) if both_ok else np.nan
        rec = dict(model=model, story_id=sid, temperature=temp, both_parse_ok=both_ok,
                   skeleton_similarity_sens=sim,
                   skeleton_similarity=sim if both_ok else 0.0,
                   skeleton_exact=float(both_ok and r1.skeleton == r2.skeleton),
                   mean_skeleton_len=(r1.skeleton_len + r2.skeleton_len) / 2,
                   consistent_run1=bool(r1.dmc_consistent), consistent_run2=bool(r2.dmc_consistent),
                   consistency_concordant=float(r1.dmc_consistent == r2.dmc_consistent),
                   both_consistent=float(r1.dmc_consistent and r2.dmc_consistent))
        for col in ('n_structures', 'decision_nodes'):
            a, b = int(r1[col]), int(r2[col])
            rec[f'{col}_run1'], rec[f'{col}_run2'] = a, b
            rec[f'{col}_absdiff'] = abs(a - b)
            rec[f'{col}_reldiff'] = abs(a - b) / max(a, b) if max(a, b) else 0.0
        if 'renders_ok' in g:
            rec['both_render'] = float(r1.renders_ok and r2.renders_ok)
        records.append(rec)
    return pd.DataFrame(records)


# ---------------------------------------------------------------------------
# 5. Statistics
# ---------------------------------------------------------------------------

def bootstrap_weights(stories, n_boot, rng):
    n = len(stories)
    return rng.multinomial(n, np.full(n, 1 / n), size=n_boot)


def cluster_bootstrap_means(df, value, groups, story_index, W):
    """Story-clustered percentile bootstrap. Same resamples are used for all groups."""
    out = []
    data = df.dropna(subset=[value])
    for key, g in data.groupby(groups, sort=False):
        agg = g.groupby('story_id')[value].agg(['sum', 'count'])
        pos = agg.index.map(story_index).to_numpy()
        num, den = W[:, pos] @ agg['sum'].to_numpy(float), W[:, pos] @ agg['count'].to_numpy(float)
        with np.errstate(invalid='ignore', divide='ignore'):
            boot = num / den
        key = key if isinstance(key, tuple) else (key,)
        out.append(dict(zip(groups, key), metric=value, n=len(g), n_stories=len(agg),
                        mean=float(g[value].mean()),
                        ci_low=float(np.nanpercentile(boot, 2.5)),
                        ci_high=float(np.nanpercentile(boot, 97.5))))
    return pd.DataFrame(out)


def interval_alpha(a, b, w=None):
    """Krippendorff's alpha, interval metric, two runs per unit, no missing values.

    Do = weighted mean of (a-b)^2; De = 2*SS/(n-1) over the pooled values, which equals
    the mean squared difference over all ordered pairs of distinct pooled values.
    w may be a (B, n) matrix of bootstrap unit weights.
    """
    a, b = np.asarray(a, float), np.asarray(b, float)
    w = np.ones((1, len(a))) if w is None else np.atleast_2d(np.asarray(w, float))
    sw = w.sum(1)
    do = (w * (a - b) ** 2).sum(1) / sw
    n = 2 * sw
    m = (w * (a + b)).sum(1) / n
    ss = (w * ((a - m[:, None]) ** 2 + (b - m[:, None]) ** 2)).sum(1)
    with np.errstate(invalid='ignore', divide='ignore'):
        de = 2 * ss / (n - 1)
        alpha = np.where(de > 0, 1 - do / de, np.nan)
    return alpha


def alpha_table(pairs, story_index, W):
    out = []
    for col in ('n_structures', 'decision_nodes'):
        for (model, temp), g in pairs.groupby(['model', 'temperature'], sort=False):
            a, b = g[f'{col}_run1'].to_numpy(), g[f'{col}_run2'].to_numpy()
            pos = g.story_id.map(story_index).to_numpy()
            point = interval_alpha(a, b)[0]
            boot = interval_alpha(a, b, W[:, pos])
            out.append(dict(model=model, temperature=temp, metric=col, n_pairs=len(g),
                            alpha=point, ci_low=np.nanpercentile(boot, 2.5),
                            ci_high=np.nanpercentile(boot, 97.5),
                            prop_constant=float(np.mean(np.r_[a, b] == np.r_[a, b][0]))))
    return pd.DataFrame(out)


def holm(ps):
    ps = np.asarray(ps, float)
    out = np.full(len(ps), np.nan)
    ok = np.isfinite(ps)
    idx = np.where(ok)[0]
    order = idx[np.argsort(ps[idx])]
    prev, m = 0.0, len(idx)
    for k, i in enumerate(order):
        prev = max(prev, min(1.0, (m - k) * ps[i]))
        out[i] = prev
    return out


def rank_biserial(x, y):
    d = np.asarray(x, float) - np.asarray(y, float)
    d = d[d != 0]
    if len(d) == 0:
        return 0.0
    r = stats.rankdata(np.abs(d))
    return float((r[d > 0].sum() - r[d < 0].sum()) / r.sum())


def wilcoxon_p(x, y):
    d = np.asarray(x, float) - np.asarray(y, float)
    if np.all(d == 0):
        return 1.0
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        return float(stats.wilcoxon(x, y, zero_method='pratt', alternative='two-sided').pvalue)


def friedman(arrays):
    mat = np.column_stack(arrays)
    if np.all(mat == mat[:, :1]):
        return 0.0, 1.0
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        res = stats.friedmanchisquare(*arrays)
    if not (np.isfinite(res.statistic) and np.isfinite(res.pvalue)):
        raise RuntimeError('Non-finite Friedman result')
    return float(res.statistic), float(res.pvalue)


def matched_family(df, value, compare_col, levels, family, strata_col=None, strata=(None,)):
    """Friedman + pairwise Wilcoxon on story-level means; Holm within the family."""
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
            omni.append(dict(family=family, metric=value, context=ctx, n_stories=n,
                             n_excluded=n_avail - n, status='insufficient data'))
            continue
        arrays = [wide[l].to_numpy(float) for l in levels]
        if k >= 3:
            chi, p = friedman(arrays)
            omni.append(dict(family=family, metric=value, context=ctx, test='Friedman',
                             n_stories=n, n_excluded=n_avail - n, k=k, chi2=chi, df=k - 1, p=p,
                             kendalls_W=chi / (n * (k - 1)), status='ok'))
        for a, b in combinations(levels, 2):
            x, y = wide[a].to_numpy(float), wide[b].to_numpy(float)
            pw.append(dict(family=family, metric=value, context=ctx, comparison=f'{a} vs {b}',
                           n_stories=n, mean_a=x.mean(), mean_b=y.mean(),
                           mean_diff=float(np.mean(x - y)), median_diff=float(np.median(x - y)),
                           rank_biserial=rank_biserial(x, y), p=wilcoxon_p(x, y)))
    omni, pw = pd.DataFrame(omni), pd.DataFrame(pw)
    if len(omni) and 'p' in omni:
        omni['p_holm'] = holm(omni['p'].to_numpy(float))
    if len(pw):
        pw['p_holm'] = holm(pw['p'].to_numpy(float))
    return omni, pw


def run_matched_tests(diagrams, pairs, models, outcomes):
    omnis, pws = [], []
    for frame, value in outcomes:
        data = diagrams if frame == 'diagram' else pairs
        for args in ((data, value, 'model', models, 'models_pooled_over_temperature'),
                     (data, value, 'model', models, 'models_within_temperature',
                      'temperature', TEMPS),
                     (data, value, 'temperature', TEMPS, 'temperatures_within_model',
                      'model', models)):
            o, p = matched_family(*args)
            omnis.append(o)
            pws.append(p)
    return pd.concat(omnis, ignore_index=True), pd.concat(pws, ignore_index=True)


def gee_models(data, outcome, size_col, label):
    """Gaussian GEE (linear probability model for binary outcomes), story clusters,
    exchangeable working correlation, robust (sandwich) SEs. Sum-to-zero coding so
    main effects are averaged over the other factor."""
    import statsmodels.api as sm
    import statsmodels.formula.api as smf
    d = data.dropna(subset=[outcome]).copy()
    d['y'] = d[outcome].astype(float)
    d['size'] = np.log1p(d[size_col].astype(float))
    tests, coefs = [], []
    for adjusted in (False, True):
        formula = 'y ~ C(model, Sum) * C(temperature, Sum)' + (' + size' if adjusted else '')
        base = dict(analysis=label, outcome=outcome, size_adjusted=adjusted, n_obs=len(d),
                    n_clusters=d.story_id.nunique())
        if d['y'].nunique() < 2:
            tests.append(dict(base, term='(model)', status='outcome constant; not estimable'))
            continue
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                res = smf.gee(formula, groups='story_id', data=d,
                              cov_struct=sm.cov_struct.Exchangeable(),
                              family=sm.families.Gaussian()).fit()
                wald = res.wald_test_terms(scalar=True).summary_frame()
        except Exception as exc:                       # report, never fabricate
            tests.append(dict(base, term='(model)', status=f'failed: {exc}'))
            continue
        for term, row in wald.iterrows():
            if term == 'Intercept':
                continue
            name = {'C(model, Sum)': 'model', 'C(temperature, Sum)': 'temperature',
                    'C(model, Sum):C(temperature, Sum)': 'model x temperature',
                    'size': 'log(1+size)'}.get(term, term)
            tests.append(dict(base, term=name, chi2=float(row['chi2']), df=int(row['df constraint']),
                              p=float(row['P>chi2']), status='ok'))
        ci = res.conf_int()
        for term in res.params.index:
            coefs.append(dict(base, term=term, estimate=res.params[term], se=res.bse[term],
                              ci_low=ci.loc[term, 0], ci_high=ci.loc[term, 1],
                              p=res.pvalues[term]))
    return pd.DataFrame(tests), pd.DataFrame(coefs)


# ---------------------------------------------------------------------------
# 6. Figures and report
# ---------------------------------------------------------------------------

def make_figures(desc, diagrams, models, outdir):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    outdir.mkdir(exist_ok=True)
    files = []
    for metric, title, fname in (
            ('dmc_consistent', 'Within-diagram DMC consistency (share of diagrams)', 'fig1_consistency.png'),
            ('skeleton_similarity', 'Between-run decision-merge skeleton similarity', 'fig2_skeleton_similarity.png')):
        sub = desc[(desc.metric == metric) & (desc.temperature != 'all')]
        fig, ax = plt.subplots(figsize=(8, 4.2))
        width = 0.8 / len(TEMPS)
        for j, t in enumerate(TEMPS):
            s = sub[sub.temperature == t].set_index('model').reindex(models)
            x = np.arange(len(models)) + (j - 1) * width
            err = np.vstack([s['mean'] - s.ci_low, s.ci_high - s['mean']])
            ax.bar(x, s['mean'], width, yerr=err, capsize=3, label=t)
        ax.set_xticks(np.arange(len(models)), models)
        lo = 0.0 if metric != 'dmc_consistent' else max(0.0, np.floor((sub.ci_low.min() - 0.02) * 50) / 50)
        ax.set_ylim(lo, 1.0 + (1.0 - lo) * 0.15)
        ax.set_title(title + (f' (axis starts at {lo:.2f})' if lo > 0 else ''))
        ax.set_ylabel('Mean (95% story-cluster bootstrap CI)')
        ax.legend(frameon=False, ncol=3, loc='upper center')
        fig.tight_layout()
        fig.savefig(outdir / fname, dpi=150)
        plt.close(fig)
        files.append(fname)
    ok = diagrams[diagrams.parse_ok]
    viol = ok.groupby('model')[[f'n_{v}' for v in VIOLATIONS]].sum().reindex(models)
    viol = viol.div(ok.groupby('model').size().reindex(models), axis=0) * 100
    viol.columns = [c[2:].replace('_', ' ') for c in viol.columns]
    ax = viol.plot(kind='bar', stacked=True, figsize=(8, 4.2), rot=0)
    ax.set_ylabel('Violations per 100 parsed diagrams')
    ax.set_title('DMC violations by type')
    ax.legend(frameon=False, fontsize=8)
    ax.figure.tight_layout()
    ax.figure.savefig(outdir / 'fig3_violations.png', dpi=150)
    plt.close(ax.figure)
    files.append('fig3_violations.png')
    comp = ok.groupby('model')[['n_if', 'n_switch', 'n_while', 'n_repeat']].mean().reindex(models)
    comp.columns = ['if', 'switch', 'while', 'repeat']
    ax = comp.plot(kind='bar', stacked=True, figsize=(8, 4.2), rot=0)
    ax.set_ylabel('Decision structures per diagram')
    ax.set_title('Decision-structure composition')
    ax.legend(frameon=False)
    ax.figure.tight_layout()
    ax.figure.savefig(outdir / 'fig4_structure_composition.png', dpi=150)
    plt.close(ax.figure)
    files.append('fig4_structure_composition.png')
    return files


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
        cells = []
        for c in cols:
            v = r[c]
            cells.append(fmt_p(v) if str(c).startswith('p') and isinstance(v, (float, np.floating))
                         else fmt(v))
        lines.append('| ' + ' | '.join(cells) + ' |')
    return '\n'.join(lines)


def ci_cell(row, digits=3):
    return f"{row['mean']:.{digits}f} [{row.ci_low:.{digits}f}, {row.ci_high:.{digits}f}]"


def build_report(ctx):
    d, pairs, desc, alphas = ctx['diagrams'], ctx['pairs'], ctx['desc'], ctx['alphas']
    models = ctx['models']
    L = [f'# Decision-Merge Consistency (DMC) analysis', '',
         f'Generated by `dmc_analysis.py` ({VERSION}). Inputs: ' +
         ', '.join(f'{m} = `{p.name}`' for m, p in ctx['books']) + '.',
         'Definitions are in `methodology.md`; every number below is backed by a CSV in this folder.', '']

    L += ['## 1. Data and extraction', '']
    q = d.groupby('model').agg(
        diagrams=('parse_ok', 'size'),
        markdown_fenced=('extraction_notes', lambda s: int(s.str.contains('MARKDOWN_FENCE').sum())),
        prose_outside=('extraction_notes', lambda s: int(s.str.contains('PROSE_OUTSIDE').sum())),
        parse_failures=('parse_ok', lambda s: int((~s).sum())),
        with_decisions=('has_decisions', 'sum')).reindex(models).reset_index()
    if 'renders_ok' in d:
        q['plantuml_rejects'] = d.groupby('model').renders_ok.apply(lambda s: int((~s).sum())).reindex(models).values
    L += [md_table(q), '']
    fails = d[~d.parse_ok]
    if len(fails):
        L += ['Parse failures (structure cannot be determined; counted as DMC-inconsistent in the primary analysis):', '']
        L += [md_table(fails[['model', 'temperature', 'run', 'excel_row', 'errors']]), '']

    L += ['## 2. Within-diagram decision-merge consistency', '',
          'A diagram is DMC-consistent when it has no unclosed, misnested or orphaned decision '
          'constructs, no invalid branch order and no dead merge. The DMC score is the share of '
          'well-formed decision structures among all decision constructs (diagrams without '
          'decisions are excluded from the score; parse failures score 0).', '']
    pooled = desc[desc.temperature == 'all']
    t = pd.DataFrame({'model': models})
    for metric, name in (('dmc_consistent', 'DMC-consistent share'), ('dmc_score', 'DMC score'),
                         ('n_structures', 'Decision structures / diagram')):
        s = pooled[pooled.metric == metric].set_index('model').reindex(models)
        t[name] = [ci_cell(r) if metric != 'n_structures' else ci_cell(r, 2) for _, r in s.iterrows()]
    L += [md_table(t), '']
    ok = d[d.parse_ok]
    v = ok.groupby('model')[[f'n_{x}' for x in VIOLATIONS] + ['n_merge_redundant', 'n_merge_terminal']].sum().reindex(models)
    v.columns = [c[2:] for c in v.columns]
    L += ['Violation counts (parsed diagrams). `merge_redundant` (merge with one incoming flow) and '
          '`merge_terminal` (all branches terminate, nothing follows) are descriptive, not violations.', '',
          md_table(v.reset_index()), '']
    s = desc[(desc.metric == 'dmc_consistent') & (desc.temperature != 'all')]
    w = s.assign(cell=s.apply(ci_cell, axis=1)).pivot(index='model', columns='temperature', values='cell').reindex(models)
    L += ['DMC-consistent share by temperature:', '', md_table(w.reset_index()), '']

    L += ['## 3. Between-run reproducibility of the decision-merge structure', '',
          'Skeleton similarity = 1 − normalised Levenshtein distance between the two runs\' '
          'decision-merge token sequences (pairs with a parse failure score 0). Exact = identical '
          'skeletons. Concordance = both runs agree on DMC consistency. Alpha = Krippendorff\'s '
          'interval alpha on the number of decision structures.', '']
    rows = []
    for (m, tt), g in pairs.groupby(['model', 'temperature'], sort=False):
        row = dict(model=m, temperature=tt)
        for metric, name in (('skeleton_similarity', 'Skeleton similarity'), ('skeleton_exact', 'Exact skeleton'),
                             ('consistency_concordant', 'Consistency concordance')):
            r = desc[(desc.metric == metric) & (desc.model == m) & (desc.temperature == tt)].iloc[0]
            row[name] = ci_cell(r)
        a = alphas[(alphas.metric == 'n_structures') & (alphas.model == m) & (alphas.temperature == tt)].iloc[0]
        row['Alpha (structures)'] = f'{fmt(a.alpha)} [{fmt(a.ci_low)}, {fmt(a.ci_high)}]'
        rows.append(row)
    rt = pd.DataFrame(rows)
    rt['model'] = pd.Categorical(rt.model, models)
    L += [md_table(rt.sort_values(['model', 'temperature'])), '']

    L += ['## 4. Hypothesis tests', '',
          'Matched tests on story-level means (each story is a block). Holm adjustment within each '
          'family (all omnibus tests of a family together; all pairwise tests of a family together). '
          'Effect sizes: Kendall\'s W (omnibus) and matched rank-biserial r (pairwise; positive = first '
          'level higher).', '']
    om = ctx['omni'].copy()
    cols = ['family', 'metric', 'context', 'n_stories', 'chi2', 'df', 'p', 'p_holm', 'kendalls_W']
    L += [md_table(om[[c for c in cols if c in om]]), '']
    pw = ctx['pairwise']
    sig = pw[pw.p_holm < 0.05]
    L += [f'{len(sig)} of {len(pw)} pairwise comparisons are significant after Holm adjustment '
          '(full list in `tests_pairwise.csv`). Significant comparisons for the pooled model family '
          'are shown below. The rank-biserial r describes how consistently one model is ahead among '
          'stories that differ; `mean_diff` is the practically interpretable magnitude.', '']
    ps = sig[sig.family == 'models_pooled_over_temperature']
    if len(ps):
        L += [md_table(ps[['metric', 'comparison', 'mean_a', 'mean_b', 'mean_diff', 'rank_biserial', 'p_holm']]), '']
    else:
        L += ['None.', '']
    L += ['GEE models (story clusters, exchangeable working correlation, robust SEs; Gaussian family with '
          'identity link, i.e. a linear probability model for binary outcomes; sum-to-zero coding). The size-adjusted '
          'models add log(1 + decision structures) for diagram outcomes and log(1 + mean skeleton '
          'length) for pair outcomes. When a model shows no variation at all (e.g. 100% consistent), '
          'the robust covariance is rank-deficient and the Wald df equal the estimable rank, which can '
          'be lower than the nominal df.', '']
    g = ctx['gee_tests']
    L += [md_table(g[[c for c in ['analysis', 'outcome', 'size_adjusted', 'term', 'chi2', 'df', 'p', 'status'] if c in g]]), '']

    L += ['## 5. Sensitivity analyses', '', ctx['sensitivity_note'], '', md_table(ctx['sensitivity']), '']
    if ctx.get('sens_tests') is not None and len(ctx['sens_tests']):
        L += ['Pooled model comparison (Friedman) under each sensitivity definition:', '',
              md_table(ctx['sens_tests']), '']

    if 'renders_ok' in d:
        L += ['## 6. Scanner validation against PlantUML', '',
              'PlantUML implicitly closes unclosed structures and accepts dead merges, so '
              '"PlantUML accepts" does not imply DMC consistency. Diagrams the scanner judges '
              'consistent but PlantUML rejects are listed in `scanner_vs_plantuml_disagreements.csv` '
              'for audit (they are usually non-structural syntax errors).', '',
              md_table(ctx['validation']), '']
        acc = d[(d.dmc_consistent == 0) & d.renders_ok & d.parse_ok]
        if len(acc):
            kinds = {v: int((acc[f'n_{v}'] > 0).sum()) for v in VIOLATIONS}
            L += ['Violation types among DMC-inconsistent diagrams that PlantUML accepts: ' +
                  ', '.join(f'{k} = {n}' for k, n in kinds.items() if n) + '.', '']
        rej = d[(d.dmc_consistent == 1) & ~d.renders_ok]
        if len(rej):
            msgs = rej.plantuml_message.str.replace(r'^line \d+ ', '', regex=True).value_counts()
            L += ['PlantUML messages for DMC-consistent diagrams that PlantUML rejects: ' +
                  '; '.join(f'"{m}" ({n})' for m, n in msgs.items()) + '.', '']

    L += ['## Limitations', '',
          '- Two runs per condition give limited precision for run-level reproducibility; confidence intervals reflect this.',
          '- Independence of the two runs cannot be verified from the workbooks.',
          '- Skeleton similarity compares control structure, not the meaning of conditions or actions; '
          'identical skeletons can still describe different workflows.',
          '- Jumps (`goto`, `label`, connectors, `back to`) can create merges outside the block structure; '
          'they are flagged but not interpreted.',
          '- Temperature settings are nominally equal across providers but may not be calibrated identically.',
          '- Krippendorff\'s alpha is unstable when counts barely vary (see `prop_constant` in `alpha_by_condition.csv`).', '']
    if ctx.get('figures'):
        L += ['## Figures', ''] + [f'![{f}](figures/{f})' for f in ctx['figures']] + ['']
    return '\n'.join(L)


METHODOLOGY = r"""# DMC methodology

## Unit of analysis
Each workbook cell is one diagram (model x story x temperature x run). Each pair of runs
(model x story x temperature) is one reproducibility unit. Stories are the independent
blocks/clusters for all inference.

## Extraction
Exactly one `@startuml ... @enduml` block must be present. Markdown fences and prose outside
the block are recorded (data quality) and ignored. Missing or multiple blocks are parse failures.

## Decision structures (UML decision node + its merge node)
| Structure | Opens | Branches | Closes (merge) | Decision nodes |
|---|---|---|---|---|
| if | `if (c) then (l)` | `elseif`/`else if`, `else` | `endif` / `end if` | 1 + number of elseif |
| switch | `switch (c)` | `case (x)` | `endswitch` (`end switch` accepted with a warning) | 1 |
| while | `while (c)` | – | `endwhile` / `end while` | 1 |
| repeat | `repeat` (merge) | – | `repeat while (c)` (decision) | 1 |

`fork`/`split` are concurrency constructs (fork/join), not decisions. They are tracked only so that
nesting is evaluated correctly and are reported separately.

## Lexical shielding
Activity labels (`:...;` and the other PlantUML activity terminators `| < > / \ ] }`), arrow labels,
notes, comments, titles/legends, styles, skinparams and swimlane names are consumed as opaque text,
so control words inside them never create structure. An activity ends at its first `;` (or at a
line ending in another terminator); trailing text such as `as alias` or `[[link]]` is ignored with a
warning. PlantUML itself only accepts a terminator at the end of a line, so such diagrams can be
DMC-consistent as written yet rejected by PlantUML; they are captured by the strict sensitivity
analysis and listed in the scanner-validation output. Unresolved preprocessing (`!include`, `!define`,
...), unterminated activities/notes/comments/conditions and legacy `(*)` syntax are parse failures,
because the control structure cannot be determined.

## Within-diagram DMC
Each decision structure is classified as:
- **well-formed**: closed by its own merge in correct nesting order, valid branch order, merge not dead;
- **unclosed**: never closed (PlantUML often closes it implicitly, but the merge is missing in the source);
- **misnested**: implicitly terminated because an enclosing structure was closed (or branched) first.

Additional violations:
- **orphan closer**: a merge (`endif`, `endwhile`, `endswitch`, `repeat while`) without its opener;
- **orphan branch**: `elseif`/`else`/`case` outside a matching structure, or `backward` outside a `repeat`;
- **branch order**: duplicate `else`, `elseif` after `else`, or `switch` without any `case`;
- **dead merge**: a merge with in-degree 0 (every branch ends in `stop`/`end`/`kill`/`detach`/`break`,
  and an `if` has an explicit `else`) followed by further executable statements, which are unreachable.

Merge in-degree for well-formed structures: `if` = non-terminating branches + 1 if there is no `else`
(implicit false path); `switch` = non-terminating cases; loops always have a reachable merge.
Descriptive (not violations): **redundant merge** (in-degree 1) and **terminal merge** (in-degree 0 with
nothing executable after it).

**DMC-consistent diagram**: zero violations of the six types above.
**DMC score** = well-formed structures / (structures + orphan closers + orphan branches); undefined for
diagrams without decision constructs. Parse failures: consistent = False and score = 0 in the primary
analysis; excluded in the sensitivity analysis.

## Between-run DMC reproducibility
The decision-merge skeleton is the ordered token sequence
IF, ELIF, ELSE, ENDIF, SWITCH, CASE, ENDSWITCH, WHILE, ENDWHILE, REPEAT, REPEATWHILE, TERM
(TERM = flow termination, which determines merge reachability).
- **Skeleton similarity** = 1 − Levenshtein(run1, run2) / max(len); two empty skeletons = 1. It is
  length-normalised, so it does not mechanically penalise larger diagrams.
- **Exact skeleton match**.
- **Consistency concordance**: both runs agree on DMC consistency.
- **Count reproducibility**: absolute and relative differences in decision structures and decision
  nodes; Krippendorff's interval alpha per model x temperature with story-cluster bootstrap CIs.
Pairs with a parse failure: similarity 0 (primary) or excluded (sensitivity).

## Inference
- 95% CIs: story-cluster percentile bootstrap (the same resamples for all groups).
- Matched tests on story-level means, three families per outcome: models pooled over temperature
  (Friedman k = 5), models within each temperature, temperatures within each model (Friedman k = 3).
  Pairwise Wilcoxon signed-rank tests (Pratt zero handling) for every pair, with Holm adjustment
  across all pairwise tests in a family and across all omnibus tests in a family. Effect sizes:
  Kendall's W and matched-pairs rank-biserial r.
- GEE (Gaussian family, identity link, exchangeable, robust SEs, story clusters, sum-to-zero coding) for model,
  temperature and model x temperature, with and without adjustment for diagram size. For binary
  outcomes this is a linear probability model, chosen because cells with 0% or 100% violations make
  logistic models non-estimable. If a model has no variation in an outcome, the robust covariance is
  rank-deficient and Wald df equal the estimable rank.
- Primary outcomes: DMC-consistent share (diagram level) and skeleton similarity (pair level).
  Secondary: DMC score, exact skeleton match, consistency concordance, count alpha.

## Sensitivity analyses
1. Parse failures excluded instead of scored as failures.
2. If a PlantUML jar is supplied: "strict" consistency = DMC-consistent AND accepted by PlantUML.
"""


# ---------------------------------------------------------------------------
# 7. Self-test
# ---------------------------------------------------------------------------

def self_test():
    def run(body, wrap=True):
        text = f'@startuml\nstart\n{body}\nstop\n@enduml' if wrap else body
        return analyse_diagram(text)

    def check(body, wrap=True, **expected):
        r = run(body, wrap)
        for k, v in expected.items():
            assert r[k] == v, (body, k, r[k], v, r['warnings'], r['errors'])
        return r

    check('if (a) then (y)\n:x;\nelse (n)\n:y;\nendif', n_if=1, n_well_formed=1, dmc_consistent=True,
          skeleton='IF ELSE ENDIF TERM', dmc_score=1.0)
    check('if (a) then (y)\n:x;', n_unclosed=1, dmc_consistent=False, dmc_score=0.0)
    check('if (a) then (y)\nwhile (b)\n:x;\nendif\nendwhile', n_misnested=1, n_orphan_closer=1,
          n_well_formed=1, dmc_consistent=False, dmc_score=1 / 3)
    check(':x;\nendif', n_orphan_closer=1, n_structures=0, dmc_score=0.0)
    check('else (n)\n:x;', n_orphan_branch=1, dmc_consistent=False)
    check('if (a) then (y)\n:x;\nelse\n:y;\nelse\n:z;\nendif', n_branch_order=1, dmc_consistent=False)
    check('if (a) then (y)\n:x;\nelse (n)\n:w;\nelseif (c) then (q)\n:v;\nendif', n_branch_order=1)
    check('if (a) then (y)\nstop\nelse (n)\nstop\nendif\n:after;', n_dead_merge=1, dmc_consistent=False,
          unreachable_statements=1)
    check(':x;\nbackward :y;', n_orphan_branch=1, dmc_consistent=False)
    check('repeat\n:x;\nbackward :y;\nrepeat while (z)', n_orphan_branch=0, dmc_consistent=True)
    check('@startuml\nstart\nif (a) then (y)\nstop\nelse (n)\nstop\nendif\n@enduml', wrap=False,
          n_dead_merge=0, n_merge_terminal=1, dmc_consistent=True)
    check('if (a) then (y)\nstop\nendif\n:x;', n_merge_redundant=1, n_dead_merge=0, dmc_consistent=True)
    check('if (a) then (y)\nif (b) then (y)\nstop\nelse (n)\nstop\nendif\nelse (n)\nstop\nendif\n:x;',
          n_dead_merge=1, n_well_formed=1, n_merge_terminal=1)
    check('repeat :Init;\n:x;\nrepeat while (more?) is (yes) not (no)', n_repeat=1, n_well_formed=1,
          skeleton='REPEAT REPEATWHILE TERM')
    check('repeat\nif (err?) then (y)\nbreak\nendif\n:x;\nrepeat while (more?)', n_structures=2,
          dmc_consistent=True)
    check('while (a) is (y)\n:x;\nendwhile (n)', n_while=1, dmc_consistent=True)
    check('while (a)\n:x;\nend while', n_while=1, dmc_consistent=True)
    check('switch (a)\ncase (x)\n:p;\ncase (y)\n:q;\nendswitch', n_switch=1, n_case=2, dmc_consistent=True)
    check('switch (a)\nendswitch', n_branch_order=1)
    check('if (a) then (y)\n:x;\nelse if (b) then (z)\n:y;\nend if', n_elif=1, decision_nodes=2,
          dmc_consistent=True, skeleton='IF ELIF ENDIF TERM')
    check(':Check if (x) then\nendif while;\n:y;', n_structures=0, dmc_consistent=True, has_decisions=False)
    check('note right\nif (a) then\nendif\nend note\n:x;', n_structures=0, parse_ok=True)
    check("/' if (a) then\nendif '/\n:x;", n_structures=0, parse_ok=True)
    check('|User|\n:a;\n|#pink|System| :b;\nif (c) then (y)\n:d;\nendif', n_if=1, dmc_consistent=True)
    check('-> if (x) then;\n:a;\n-[#red]-> endif;', n_structures=0, dmc_consistent=True)
    check('Alias: :a;\n:b;', parse_ok=True, n_structures=0)
    check('fork\nif (a) then (y)\n:x;\nendif\nfork again\n:z;\nend fork', n_fork=1, n_if=1,
          dmc_consistent=True)
    check('fork\nif (a) then (y)\n:x;\nend fork', n_misnested=1, dmc_consistent=False)
    check(':Multi-line\nlabel with if (x)\nending;\nif (a) then (y)\n:x;\nendif', n_if=1)
    check(':Unterminated\nif (a) then (y)', parse_ok=False)
    check('!include foo.puml\n:x;', parse_ok=False)
    check('if (a\n and b) then (y)\n:x;\nendif', n_if=1, dmc_consistent=True)
    r = check('Here is the diagram:\n```plantuml\n@startuml\nstart\n:x;\nstop\n@enduml\n```', wrap=False,
              parse_ok=True)
    assert 'MARKDOWN_FENCE' in r['extraction_notes'] and 'PROSE_OUTSIDE_BLOCK' in r['extraction_notes']
    check('no diagram here', wrap=False, parse_ok=False)
    check('@startuml\n:a;\n@enduml\n@startuml\n:b;\n@enduml', wrap=False, parse_ok=False)

    assert skeleton_similarity('', '') == 1.0
    assert skeleton_similarity('IF ENDIF', 'IF ENDIF') == 1.0
    assert abs(skeleton_similarity('IF ELSE ENDIF', 'IF ENDIF') - 2 / 3) < 1e-12
    a, b = np.array([0, 1, 2, 3, 5.]), np.array([0, 2, 2, 4, 4.])
    vals = np.r_[a, b]
    de = np.mean([(x - y) ** 2 for i, x in enumerate(vals) for j, y in enumerate(vals) if i != j])
    assert abs(interval_alpha(a, b)[0] - (1 - np.mean((a - b) ** 2) / de)) < 1e-12
    assert interval_alpha([1, 2, 3], [1, 2, 3])[0] == 1.0
    assert np.isnan(interval_alpha([1, 1], [1, 1])[0])
    assert np.allclose(holm([.01, .02, .03]), [.03, .04, .04])
    assert rank_biserial([1, 2, 3], [0, 0, 0]) == 1.0 and rank_biserial([1, 1], [1, 1]) == 0.0
    print('Self-tests passed')


# ---------------------------------------------------------------------------
# 8. Main pipeline
# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--input', action='append', help='MODEL=WORKBOOK (repeat for each model)')
    ap.add_argument('--sheet', default='auto')
    ap.add_argument('--output', default='dmc_results')
    ap.add_argument('--plantuml-jar', help='Optional plantuml.jar for syntax validation')
    ap.add_argument('--java', default='java')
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
        m, p = x.split('=', 1)
        books.append((m.strip(), Path(p)))
    models = [m for m, _ in books]
    if any(not m for m in models) or len(set(models)) != len(models):
        ap.error('Model labels must be non-empty and unique')
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)

    frames = [load_book(p, m, args.sheet) for m, p in books]
    story_sets = [set(f.story_id) for f in frames]
    if any(s != story_sets[0] for s in story_sets[1:]):
        raise ValueError('Workbooks contain different story sets; matched analysis impossible')
    d = pd.concat(frames, ignore_index=True)

    if args.plantuml_jar:
        print('Running PlantUML syntax check ...', flush=True)
        res = plantuml_check([b or None for b in d.uml_block], args.plantuml_jar, args.java)
        d['renders_ok'] = [r[0] for r in res]
        d['plantuml_message'] = [r[1] for r in res]

    d['dmc_score_sens'] = d.dmc_score.where(d.parse_ok)
    d.loc[~d.parse_ok, 'dmc_score'] = 0.0
    d['dmc_consistent'] = d.dmc_consistent.astype(float)
    d['dmc_consistent_sens'] = d.dmc_consistent.where(d.parse_ok)
    if 'renders_ok' in d:
        d['dmc_consistent_strict'] = (d.dmc_consistent.astype(bool) & d.renders_ok).astype(float)
    pairs = make_pairs(d)

    rng = np.random.default_rng(args.seed)
    stories = sorted(d.story_id.unique())
    story_index = {s: i for i, s in enumerate(stories)}
    W = bootstrap_weights(stories, args.bootstrap, rng)

    def describe(frame, metrics):
        parts = []
        for metric in metrics:
            if metric not in frame:
                continue
            parts.append(cluster_bootstrap_means(frame, metric, ['model', 'temperature'], story_index, W))
            parts.append(cluster_bootstrap_means(frame, metric, ['model'], story_index, W).assign(temperature='all'))
        return pd.concat(parts, ignore_index=True)

    diag_metrics = ['dmc_consistent', 'dmc_score', 'n_structures', 'decision_nodes', 'skeleton_len',
                    'dmc_consistent_sens', 'dmc_score_sens', 'dmc_consistent_strict']
    pair_metrics = ['skeleton_similarity', 'skeleton_exact', 'consistency_concordant', 'both_consistent',
                    'n_structures_reldiff', 'skeleton_similarity_sens']
    desc = pd.concat([describe(d, diag_metrics), describe(pairs, pair_metrics)], ignore_index=True)
    alphas = alpha_table(pairs, story_index, W)

    outcomes = [('diagram', 'dmc_consistent'), ('pair', 'skeleton_similarity'),
                ('diagram', 'dmc_score'), ('pair', 'skeleton_exact')]
    omni, pairwise = run_matched_tests(d, pairs, models, outcomes)

    gt, gc = [], []
    for data, outcome, size, label in ((d, 'dmc_consistent', 'n_structures', 'primary'),
                                       (pairs, 'skeleton_similarity', 'mean_skeleton_len', 'primary'),
                                       (d, 'dmc_score', 'n_structures', 'secondary'),
                                       (d, 'dmc_consistent_sens', 'n_structures', 'sensitivity'),
                                       (pairs, 'skeleton_similarity_sens', 'mean_skeleton_len', 'sensitivity')):
        t, c = gee_models(data, outcome, size, label)
        gt.append(t)
        gc.append(c)
    gee_tests, gee_coefs = pd.concat(gt, ignore_index=True), pd.concat(gc, ignore_index=True)

    sens_metrics = [('dmc_consistent', 'Consistent (primary)'), ('dmc_consistent_sens', 'Consistent (failures excluded)'),
                    ('dmc_consistent_strict', 'Consistent AND PlantUML-accepted'),
                    ('skeleton_similarity', 'Similarity (primary)'), ('skeleton_similarity_sens', 'Similarity (failures excluded)')]
    sens = pd.DataFrame({'model': models})
    for metric, name in sens_metrics:
        s = desc[(desc.metric == metric) & (desc.temperature == 'all')].set_index('model').reindex(models)
        if s['mean'].notna().any():
            sens[name] = [ci_cell(r) for _, r in s.iterrows()]
    sens_tests = []
    for frame, metric in ((d, 'dmc_consistent_sens'), (pairs, 'skeleton_similarity_sens'),
                          (d, 'dmc_consistent_strict')):
        if metric in frame:
            o, _ = matched_family(frame, metric, 'model', models, 'sensitivity')
            sens_tests.append(o)
    sens_tests = pd.concat(sens_tests, ignore_index=True)[['metric', 'n_stories', 'chi2', 'df', 'p', 'kendalls_W']]

    validation = None
    if 'renders_ok' in d:
        validation = d.groupby('model').apply(lambda g: pd.Series(dict(
            diagrams=len(g),
            plantuml_accepts=int(g.renders_ok.sum()),
            consistent_and_accepted=int((g.dmc_consistent.astype(bool) & g.renders_ok).sum()),
            consistent_but_rejected=int((g.dmc_consistent.astype(bool) & ~g.renders_ok).sum()),
            inconsistent_but_accepted=int((~g.dmc_consistent.astype(bool) & g.renders_ok).sum()),
            inconsistent_and_rejected=int((~g.dmc_consistent.astype(bool) & ~g.renders_ok).sum()),
            scanner_failure_but_accepted=int((~g.parse_ok & g.renders_ok).sum()))),
            include_groups=False).reindex(models).reset_index()
        dis = d[(d.dmc_consistent.astype(bool) != d.renders_ok) | (~d.parse_ok & d.renders_ok)]
        dis.drop(columns=['uml_block']).to_csv(out / 'scanner_vs_plantuml_disagreements.csv', index=False)
        validation.to_csv(out / 'scanner_vs_plantuml.csv', index=False)

    d.drop(columns=['uml_block']).to_csv(out / 'diagrams.csv', index=False)
    pairs.to_csv(out / 'pairs.csv', index=False)
    desc.to_csv(out / 'descriptives.csv', index=False)
    alphas.to_csv(out / 'alpha_by_condition.csv', index=False)
    omni.to_csv(out / 'tests_omnibus.csv', index=False)
    pairwise.to_csv(out / 'tests_pairwise.csv', index=False)
    gee_tests.to_csv(out / 'gee_wald_tests.csv', index=False)
    gee_coefs.to_csv(out / 'gee_coefficients.csv', index=False)
    sens.to_csv(out / 'sensitivity.csv', index=False)
    (out / 'methodology.md').write_text(METHODOLOGY, encoding='utf-8')

    figures = [] if args.no_figures else make_figures(desc, d, models, out / 'figures')
    note = ('Primary: parse failures count as DMC-inconsistent (score 0, similarity 0). '
            'Sensitivity 1 excludes them. ' +
            ('Sensitivity 2 additionally requires PlantUML to accept the diagram.'
             if 'renders_ok' in d else 'Sensitivity 2 requires --plantuml-jar and was not run.'))
    report = build_report(dict(diagrams=d, pairs=pairs, desc=desc, alphas=alphas, models=models,
                               books=books, omni=omni, pairwise=pairwise, gee_tests=gee_tests,
                               sensitivity=sens, sens_tests=sens_tests, sensitivity_note=note,
                               validation=validation, figures=figures))
    (out / 'report.md').write_text(report, encoding='utf-8')

    import scipy
    import statsmodels
    meta = dict(version=VERSION, script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                inputs=[dict(model=m, path=str(p.resolve()), sha256=hashlib.sha256(p.read_bytes()).hexdigest())
                        for m, p in books],
                options={k: v for k, v in vars(args).items()},
                n_diagrams=len(d), n_pairs=len(pairs), n_stories=len(stories),
                versions=dict(python=platform.python_version(), numpy=np.__version__, pandas=pd.__version__,
                              scipy=scipy.__version__, statsmodels=statsmodels.__version__))
    if args.plantuml_jar:
        meta['plantuml_jar_sha256'] = hashlib.sha256(Path(args.plantuml_jar).read_bytes()).hexdigest()
    (out / 'run_metadata.json').write_text(json.dumps(meta, indent=2), encoding='utf-8')

    print(f'Diagrams: {len(d)}  parse failures: {int((~d.parse_ok).sum())}  pairs: {len(pairs)}')
    summary = desc[(desc.temperature == 'all') & desc.metric.isin(['dmc_consistent', 'skeleton_similarity'])]
    print(summary.pivot(index='model', columns='metric', values='mean').reindex(models).round(3).to_string())
    print(f'Report: {(out / "report.md").resolve()}')


if __name__ == '__main__':
    main()
