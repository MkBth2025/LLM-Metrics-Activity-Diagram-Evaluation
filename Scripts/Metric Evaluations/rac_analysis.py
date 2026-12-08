#!/usr/bin/env python3
"""Requirement Action Coverage (RAC) of LLM-generated PlantUML activity diagrams.

RAC asks: how many of the actions a user story requests appear in the diagram?

  RAC(diagram) = covered requirements / requirements of the story

Design
  * Requirement inventory, shared by all models/temperatures/runs of a story:
    actions requested in the "I want / need / would like" clause, one requirement
    per (verb, object) pair, extracted with a dependency parser (spaCy). The
    "so that" rationale is NOT required (it states a motive, not a function); it is
    reported as a separate secondary outcome.
  * Candidates: action labels of the diagram (shared GED-2.0 parser) and decision
    conditions (a decision such as "Ad approved?" evidences an approval step).
  * Matching is lexical-semantic and fully transparent: verb evidence (same lemma,
    WordNet synonym, derivationally related noun/adjective such as "validation" or
    "searchable", or a small documented user/system perspective table such as
    view <-> display) multiplied by weighted object-word coverage (head noun weight
    2, modifiers 1; WordNet noun synonyms count 0.8). A requirement is covered when
    its best candidate scores >= 0.5. Negation mismatches block a match.
  * Chance baseline: each diagram is also scored against the requirements of a
    different story; chance-corrected RAC = (RAC - b) / (1 - b).
  * Validation: the script writes two annotation sheets (inventory review and a
    stratified, model-blinded sample of match decisions). When they are filled in
    and passed back (--inventory-review, --match-annotations), the reviewed
    inventory is used for scoring and extraction precision/recall and matching
    agreement (precision, recall, F1, Cohen's kappa; held-out threshold check) are
    reported. Without them the report states plainly that results are unvalidated.

Statistics follow the DMC/GED/TJS analyses (story-cluster bootstrap CIs, matched
Friedman/Wilcoxon with Holm and effect sizes, GEE with model x temperature).

Install:   pip install numpy pandas scipy statsmodels matplotlib networkx openpyxl spacy nltk
           python -m spacy download en_core_web_sm
           python -c "import nltk; nltk.download('wordnet'); nltk.download('omw-1.4')"
Run:       python rac_analysis.py --input GPT=UserStories_Chatgpt.xlsx --input ...
           [--inventory-review reviewed_inventory.csv] [--match-annotations annotated.csv]
Self-test: python rac_analysis.py --self-test
(ged_analysis.py must be next to this script or given with --ged-module.)
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import platform
import re
import sys
from dataclasses import dataclass, field, asdict
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

VERSION = 'RAC-2.0'
G = None            # shared GED module (parser + statistics)
NLP = None          # spaCy pipeline
WN = None           # NLTK WordNet

WRAPPERS = {'want', 'need', 'like', 'allow', 'enable', 'let', 'help', 'try', 'wish', 'able', 'have', 'make', 'get'}
LIGHT_VERBS = {'be', 'have', 'do'}
# Software/organisational agents of control clauses ("the system to X") are never patients.
AGENTS = {'system', 'app', 'application', 'game', 'platform', 'tool', 'service', 'site', 'website', 'software',
          'device', 'server', 'program', 'portal', 'admin', 'administrator', 'user', 'customer', 'player', 'student'}
STOP = set('''a an the of to for in on at by with and or is are be been being it its this that these those as from
into than then so if not no do does did has have had was were will would can could should may might must shall
my our your their his her them they we i me us you he she any all each every some via per own other others
also just only very more most such about up out'''.split())
# User-perspective verbs in stories vs system-perspective verbs in diagrams (and vice versa).
PERSPECTIVE = [{'view', 'see', 'browse', 'access', 'check', 'read', 'look', 'display', 'show', 'present', 'list', 'render'},
               {'receive', 'get', 'send', 'notify', 'email', 'alert', 'deliver', 'push', 'display', 'show', 'present'},
               {'ask', 'inquire', 'submit', 'enter', 'post'},
               {'submit', 'enter', 'provide', 'input', 'fill', 'upload', 'send', 'save', 'store', 'record', 'capture',
                'create', 'add'},
               {'search', 'find', 'query', 'filter', 'lookup', 'look'},
               {'log', 'login', 'signin', 'authenticate', 'sign'},
               {'download', 'export', 'retrieve', 'fetch', 'get'},
               {'pay', 'purchase', 'buy', 'checkout', 'charge'}]
OPPOSITES = [({'add', 'create', 'insert'}, {'delete', 'remove', 'erase'}), ({'enable', 'activate'}, {'disable', 'deactivate'}),
             ({'show', 'display'}, {'hide'}), ({'grant', 'allow', 'approve'}, {'revoke', 'deny', 'reject'}),
             ({'lock'}, {'unlock'}), ({'upload'}, {'download'}), ({'publish'}, {'unpublish'}),
             ({'subscribe'}, {'unsubscribe'}), ({'accept'}, {'decline', 'reject'})]


def load_resources(ged_path, spacy_model='en_core_web_sm'):
    global G, NLP, WN
    path = Path(ged_path).resolve()
    spec = importlib.util.spec_from_file_location('ged_analysis_shared', path)
    module = importlib.util.module_from_spec(spec)
    sys.modules['ged_analysis_shared'] = module
    spec.loader.exec_module(module)
    G = module
    import spacy
    NLP = spacy.load(spacy_model, disable=['ner'])
    from nltk.corpus import wordnet
    wordnet.ensure_loaded()
    WN = wordnet
    return path


# ---------------------------------------------------------------------------
# 1. Lexical semantics
# ---------------------------------------------------------------------------

def words(text):
    return re.findall(r"[a-z0-9]+", str(text).lower().replace('\\n', ' '))


@lru_cache(maxsize=200000)
def verb_lemma(word):
    return WN.morphy(word, 'v') or word


@lru_cache(maxsize=200000)
def noun_lemma(word):
    return WN.morphy(word, 'n') or word


@lru_cache(maxsize=100000)
def verb_synonyms(verb, senses=3):
    syn = {verb}
    for s in WN.synsets(verb, 'v')[:senses]:
        syn.update(l.name().lower() for l in s.lemmas() if '_' not in l.name())
    return frozenset(syn)


@lru_cache(maxsize=100000)
def perspective_group(verb):
    out = set()
    for grp in PERSPECTIVE:
        if verb in grp:
            out |= grp
    return frozenset(out)


@lru_cache(maxsize=200000)
def word_verbs(word):
    """Verbs a label word can evidence: its verb lemma, and verbs derivationally related
    to its noun/adjective senses (validation -> validate, searchable -> search)."""
    out = {verb_lemma(word)} if WN.synsets(word, 'v') else set()
    for pos in ('n', 'a', 's'):
        for s in WN.synsets(word, pos)[:4]:
            for l in s.lemmas():
                if l.name().lower() != word and noun_lemma(word) != l.name().lower() and pos == 'n':
                    continue
                for d in l.derivationally_related_forms():
                    if d.synset().pos() == 'v' and '_' not in d.name():
                        out.add(d.name().lower())
    if word.endswith('able') and len(word) > 6:          # searchable, editable
        out.add(verb_lemma(word[:-4]))
        out.add(verb_lemma(word[:-4] + 'e'))
    return frozenset(out)


@lru_cache(maxsize=200000)
def noun_synonyms(word, senses=2):
    syn = {noun_lemma(word)}
    for s in WN.synsets(word, 'n')[:senses]:
        syn.update(l.name().lower() for l in s.lemmas() if '_' not in l.name())
    return frozenset(syn)


def verb_similarity(req_verb, cand_words, use_perspective=True):
    """Best verb evidence in a candidate label and the index of the evidencing word."""
    best, where = 0.0, None
    req_syn = verb_synonyms(req_verb)
    persp = perspective_group(req_verb) if use_perspective else frozenset()
    for i, w in enumerate(cand_words):
        for v in word_verbs(w):
            if v == req_verb:
                score = 1.0 if verb_lemma(w) == req_verb else 0.9
            elif v in req_syn or req_verb in verb_synonyms(v):
                score = 0.8
            elif v in persp:
                score = 0.8
            else:
                continue
            if score > best:
                best, where = score, i
    return best, where


def opposite(a, b):
    return any((a in x and b in y) or (b in x and a in y) for x, y in OPPOSITES)


# ---------------------------------------------------------------------------
# 2. Requirement extraction
# ---------------------------------------------------------------------------

@dataclass
class Requirement:
    req_id: str
    source: str                     # goal | rationale
    verb: str
    object_text: str
    head: str
    modifiers: tuple
    negated: bool = False
    rule: str = ''
    text: str = ''

    def object_words(self):
        return [(self.head, 2.0)] * bool(self.head) + [(m, 1.0) for m in self.modifiers]


GOAL_RE = re.compile(r"\bI\s+(?:really\s+)?(?:want|need|would\s+like|wish|expect)\b\s*(?:to\s+)?(.+)", re.I | re.S)
SPLIT_RE = re.compile(r"\s*(?:,\s*)?\b(?:so\s+that|in\s+order\s+to|so\s+i\s+can)\b", re.I)


def split_story(story):
    m = GOAL_RE.search(story)
    if not m:
        return None, None
    parts = SPLIT_RE.split(m.group(1), maxsplit=1)
    goal = parts[0].strip().rstrip(',.')
    goal = re.sub(r'^(?:to\s+)?be\s+able\s+to\s+', '', goal, flags=re.I)
    return goal, (parts[1].strip().rstrip('.') if len(parts) > 1 else '')


@lru_cache(maxsize=200000)
def norm(word):
    """Shared word normalisation for requirements and labels: WordNet noun, then verb
    lemma, then a conservative plural rule."""
    w = word.lower()
    for pos in ('n', 'v', 'a'):
        m = WN.morphy(w, pos)
        if m:
            return m
    if w.endswith('ies') and len(w) > 4:
        return w[:-3] + 'y'
    if w.endswith('s') and not w.endswith('ss') and len(w) > 3:
        return w[:-1]
    return w


def content(tokens):
    out = []
    for t in tokens:
        if t.is_punct or t.pos_ in ('DET', 'PRON', 'CCONJ', 'ADP', 'PART', 'AUX', 'SCONJ', 'PUNCT') or t.lower_ in STOP:
            continue
        out.extend(norm(w) for w in re.findall(r'[a-z0-9]+', t.lower_) if w not in STOP)
    return out


def np_parts(head):
    """Head noun plus content modifiers (compounds, adjectives, nominal/possessive
    modifiers, prepositional objects inside the NP), excluding coordinated nouns."""
    blocked = {x.i for c in head.children if c.dep_ in ('conj', 'cc') for x in c.subtree}
    blocked |= {x.i for c in head.children if c.dep_ in ('relcl', 'acl', 'advcl') for x in c.subtree}
    toks = [t for t in head.subtree if t.i not in blocked and t.i != head.i]
    hl = norm(head.lower_) if re.fullmatch(r'[a-z0-9]+', head.lower_) else head.lemma_.lower()
    mods = [w for w in content(toks) if w != hl]
    text = ' '.join(t.text for t in sorted([*toks, head], key=lambda t: t.i) if t.pos_ != 'DET')
    return (hl if not head.is_stop else ''), tuple(dict.fromkeys(mods)), text


def coordinated(token, pos):
    return [token] + [c for c in token.conjuncts if c.pos_ in pos]


def verb_frames(verb, inherited=None):
    """Object head tokens of one verb (direct, passive subject, mis-parsed participle
    complement, inherited shared object, or prepositional object as fallback)."""
    objs = [c for c in verb.children if c.dep_ in ('dobj', 'obj', 'attr', 'oprd', 'nsubjpass')]
    if not objs:                                    # "view scanned images" parsed as ccomp
        for c in verb.children:
            if c.dep_ in ('ccomp', 'xcomp') and c.tag_ in ('VBN', 'VBD'):
                objs = [g for g in c.children if g.dep_ in ('dobj', 'obj')][:1]
                if objs:
                    break
    if not objs and inherited is not None:
        objs = [inherited]
    if not objs:                                    # "search for courses", "reload from checkpoint"
        objs = [g for c in verb.children if c.dep_ in ('prep', 'dative')
                for g in c.children if g.dep_ == 'pobj'][:1]
    return objs


LEADING_COORD = re.compile(r'^((?:[a-z]+\s*,\s*)+[a-z]+\s*,?\s*(?:and|or)\s+[a-z]+|[a-z]+\s+(?:and|or)\s+[a-z]+)\s+(.+)$', re.I)


def expand_coordinated_verbs(text):
    """'create, update, and delete X' -> ['create X', 'update X', 'delete X'] when every
    listed word has a WordNet verb sense (the small parser often mis-tags such lists)."""
    m = LEADING_COORD.match(text.strip())
    if not m:
        return [text]
    verbs = [w for w in re.split(r'\s*,\s*(?:and\s+|or\s+)?|\s+(?:and|or)\s+', m.group(1)) if w]
    if len(verbs) < 2 or not all(WN.synsets(v.lower(), 'v') for v in verbs):
        return [text]
    return [f'{v} {m.group(2)}' for v in verbs]


def split_verb_phrases(text):
    """Split clause-level coordination ('detect cheating, notify offenders, and suspend
    accounts') at commas/and/or when the next segment is itself a verb phrase: at least
    two words, a WordNet verb first, and parsed as a verb by spaCy."""
    pieces = re.split(r'(\s*,\s*(?:and|or)?\s*|\s+(?:and|or)\s+)', text.strip())
    segments, cur = [], pieces[0]
    for sep, seg in zip(pieces[1::2], pieces[2::2]):
        w = seg.split()
        is_vp = (len(w) >= 2 and WN.synsets(w[0].lower(), 'v') and
                 NLP('I ' + seg)[1].tag_ in ('VB', 'VBP') and NLP('I ' + seg)[1].dep_ == 'ROOT')
        if is_vp and len(cur.split()) >= 2 and WN.synsets(cur.split()[0].lower(), 'v'):
            segments.append(cur)
            cur = seg
        else:
            cur += sep + seg
    segments.append(cur)
    return segments


def extract_clause(text, source):
    reqs = []
    for seg in split_verb_phrases(text):
        for part in expand_coordinated_verbs(seg):
            rule = ('vp_split;' if seg != text else '') + ('coordination;' if part != seg else '')
            reqs += _extract_clause(part, source, rule)
    return reqs


def _extract_clause(text, source, rule):
    """Verb-initial clauses are parsed as 'I <clause>' (so that record/update/display are
    tagged as verbs); NP-initial clauses as 'I want <clause>' (object control:
    'the system to display X', 'events to be recorded', 'items to be searchable')."""
    reqs = []
    first = text.split()[0].lower() if text.split() else ''
    verb_initial = bool(WN.synsets(first, 'v')) and first not in ('the', 'a', 'an', 'my', 'our', 'all', 'each')
    doc = NLP(('I ' if verb_initial else 'I want ') + text.strip())
    root = next((t for t in doc if t.dep_ == 'ROOT'), None)
    if root is None:
        return reqs
    head = None
    if verb_initial and root.pos_ in ('VERB', 'AUX') and root.lemma_.lower() not in LIGHT_VERBS:
        head = root
    elif verb_initial and doc[1].dep_ == 'ROOT':      # verb mis-tagged (e.g. 'reload' as ADV)
        head = doc[1]
        rule += 'forced_verb;'
    else:
        anchor = root if root.lemma_.lower() == 'want' else None
        cands = [c for c in (anchor.children if anchor is not None else doc)
                 if c.dep_ in ('xcomp', 'ccomp') and c.pos_ in ('VERB', 'AUX')]
        if cands:
            head, rule = cands[0], rule + 'control;'
    if head is not None and head.lemma_.lower() == 'be':
        adj = next((c for c in head.children if c.dep_ == 'acomp' and c.pos_ == 'ADJ'), None)
        subj = next((c for c in head.children if c.dep_ in ('nsubj', 'nsubjpass')), None)
        vs = sorted(v for v in word_verbs(adj.lower_) if v != adj.lower_) if adj is not None else []
        if vs and subj is not None:
            h, m, txt = np_parts(subj)
            return [Requirement('', source, vs[0], txt, h, m, False, rule + 'adjective', text)]
        head = None
    if head is None and not verb_initial:
        # Parser missed the control verb: "<NP> to [be] <verb> <rest>" with a WordNet verb.
        m = re.match(r'^(.*?)\bto\s+(be\s+)?(\w+)\b\s*(.*)$', text.strip(), re.I)
        if m and m.group(1).strip() and WN.synsets(m.group(3).lower(), 'v'):
            verb = verb_lemma(m.group(3).lower())
            if m.group(2):                          # passive: the NP is the object
                toks = [norm(w) for w in words(m.group(1)) if w not in STOP]
                return [Requirement('', source, verb, m.group(1).strip(), toks[-1] if toks else '',
                                    tuple(dict.fromkeys(toks[:-1])), False, rule + 'control_fallback;passive', text)]
            return _extract_clause(f'{m.group(3)} {m.group(4)}'.strip(), source, rule + 'control_fallback;')
    if head is None:
        nouns = [t for t in doc if t.pos_ in ('NOUN', 'PROPN') and t.dep_ in ('dobj', 'ROOT', 'nsubj', 'attr')]
        if nouns:
            h, m, txt = np_parts(nouns[0])
            reqs.append(Requirement('', source, '', txt, h, m, False, rule + 'nominal', text))
        return reqs
    while head.lemma_.lower() in WRAPPERS | {'know', 'see', 'ensure'}:   # allow X to Y, know whether Y
        comp = [c for c in head.children if c.dep_ in ('xcomp', 'ccomp') and c.pos_ in ('VERB', 'AUX')]
        if not comp:
            break
        head, rule = comp[0], rule + 'wrapper;'
    family = sorted(coordinated(head, ('VERB',)), key=lambda t: t.i)
    shared = None
    for v in reversed(family):                      # right-node raising of a shared object
        objs = verb_frames(v)
        if objs and objs[0].dep_ in ('dobj', 'obj'):
            shared = objs[0]
            break
    for v in family:
        lemma = v.lemma_.lower() if v.pos_ in ('VERB', 'AUX') else verb_lemma(v.lower_)
        prt = [c.lower_ for c in v.children if c.dep_ == 'prt']
        if lemma in LIGHT_VERBS and not prt:
            objs = verb_frames(v)                     # "have an updated roadmap": nominal requirement
            for o in objs[:1]:
                h, m, txt = np_parts(o)
                reqs.append(Requirement('', source, '', txt, h, m, False, rule + 'light_verb_nominal', text))
            continue
        neg = any(c.dep_ == 'neg' for c in v.children) or (v is not head and any(c.dep_ == 'neg' for c in head.children))
        objs = verb_frames(v, shared)
        if not objs and v is head and head.dep_ in ('ccomp', 'xcomp'):
            # Noun phrase mis-attached as adverbial ("display the most recent year").
            objs = [c for c in v.children if c.dep_ == 'npadvmod' and c.pos_ in ('NOUN', 'PROPN')][:1]
        if not objs and v is head and head.dep_ in ('ccomp', 'xcomp'):   # "items to unlock": patient subject
            objs = [c for c in v.children if c.dep_ == 'nsubj' and c.pos_ in ('NOUN', 'PROPN')
                    and norm(c.lower_) not in AGENTS][:1]
        if objs and objs[0].pos_ == 'PRON':           # "place them in a queue": use the PP object
            pobj = [g for c in v.children if c.dep_ == 'prep' for g in c.children if g.dep_ == 'pobj']
            objs = pobj[:1]
        if not objs:
            reqs.append(Requirement('', source, lemma, '', '', tuple(content_words(prt)), neg, rule + 'verb_only', text))
            continue
        for o in coordinated(objs[0], ('NOUN', 'PROPN')):
            h, m, txt = np_parts(o)
            reqs.append(Requirement('', source, lemma, txt, h, m, neg,
                                    rule + ('passive' if o.dep_ == 'nsubjpass' else 'active'), text))
    return reqs


def content_words(ws):
    return [w for w in ws if w not in STOP]


def story_requirements(story):
    goal, rationale = split_story(story)
    if goal is None:
        return [], 'no "I want/need/would like" clause'
    reqs = extract_clause(goal, 'goal')
    if not reqs:                                    # last resort, flagged for review
        chunk = next(iter(NLP(goal).noun_chunks), None)
        if chunk is not None:
            h, m, txt = np_parts(chunk.root)
            reqs = [Requirement('', 'goal', '', txt, h, m, False, 'fallback_nominal', goal)]
    if rationale:
        reqs += extract_clause(rationale, 'rationale')
    seen, out = set(), []
    for r in reqs:
        key = (r.source, r.verb, r.head, r.modifiers)
        if key in seen or not (r.verb or r.head):
            continue
        seen.add(key)
        r.req_id = f'{"G" if r.source == "goal" else "R"}{len([x for x in out if x.source == r.source]) + 1}'
        out.append(r)
    if not any(r.source == 'goal' for r in out):
        return out, 'no goal action extracted'
    return out, ''


def requirement_from_text(req_id, source, verb, object_text, rule='reviewed'):
    """Build a requirement from reviewed text (inventory review sheet)."""
    toks = [norm(w) for w in words(object_text) if w not in STOP]
    head = toks[-1] if toks else ''
    return Requirement(req_id, source, verb_lemma(str(verb).strip().lower()) if str(verb).strip() else '',
                       object_text, head, tuple(dict.fromkeys(toks[:-1])), False, rule,
                       f'{verb} {object_text}'.strip())


# ---------------------------------------------------------------------------
# 3. Matching
# ---------------------------------------------------------------------------

NEG_WORDS = {'not', 'no', 'never', 'cannot', 'without', 'unable', 'deny', 'denied'}


def candidates(g, include_decisions=True):
    out = []
    for i, (t, label) in enumerate(zip(g.types, g.labels)):
        if t == 'action' or (include_decisions and t == 'decision'):
            w = words(label)
            if w:
                out.append(dict(node=i, type=t, label=label, words=w))
    return out


def score(req, cand, use_perspective=True):
    """Return (score in [0,1], verb evidence, object coverage, reason)."""
    w = cand['words']
    if req.verb:
        vs, where = verb_similarity(req.verb, w, use_perspective)
        if vs == 0:
            return 0.0, 0.0, 0.0, 'no_verb_evidence'
        if any(opposite(req.verb, verb_lemma(x)) for x in w) and req.verb not in {verb_lemma(x) for x in w}:
            return 0.0, vs, 0.0, 'opposite_verb'
    else:
        vs, where = 1.0, None                       # nominal requirement: object only
    if req.negated != bool(NEG_WORDS & set(w)) and cand['type'] == 'action':
        return 0.0, vs, 0.0, 'negation_mismatch'
    rest = [x for k, x in enumerate(w) if k != where and x not in STOP]
    normed = {norm(x) for x in rest}
    syn = set().union(*[noun_synonyms(x) for x in rest]) if rest else set()
    obj = []
    if req.head:
        obj.append((req.head, 0.6 if req.modifiers else 1.0))
    for m in req.modifiers:
        obj.append((m, (0.4 if req.head else 1.0) / len(req.modifiers)))
    if not obj:
        return vs, vs, 1.0, 'verb_only_requirement'
    derived = set().union(*[word_verbs(x) for x in rest]) if rest else set()
    cov = 0.0
    for word, weight in obj:
        if word in normed:
            cov += weight
        elif word in syn or (normed & noun_synonyms(word)) or (word_verbs(word) & derived):
            cov += 0.8 * weight                       # synonym or shared derivation (recommended ~ recommendation)
    return vs * cov, vs, cov, ''


def best_match(req, cands, use_perspective=True):
    best = dict(score=0.0, verb=0.0, object=0.0, label='', node=None, type='', reason='no_candidates')
    for c in cands:
        s, vs, cov, reason = score(req, c, use_perspective)
        if s > best['score'] or best['node'] is None:
            best = dict(score=s, verb=vs, object=cov, label=c['label'], node=c['node'], type=c['type'], reason=reason)
    return best


def coverage(reqs, cands, tau, use_perspective=True):
    scores = [best_match(r, cands, use_perspective)['score'] for r in reqs]
    if not scores:
        return dict(rac=np.nan, rac_graded=np.nan, fcr=np.nan, n_requirements=0)
    return dict(rac=float(np.mean([s >= tau for s in scores])), rac_graded=float(np.mean(scores)),
                fcr=float(all(s >= tau for s in scores)), n_requirements=len(scores))


# ---------------------------------------------------------------------------
# 4. Inventory review and match annotation (validation)
# ---------------------------------------------------------------------------

YES = {'y', 'yes', '1', 'true', 'covered', 'keep'}
NO = {'n', 'no', '0', 'false', 'not covered', 'drop'}


def write_inventory_sheet(inventory, path, extra_rows=2):
    rows = []
    for sid, (story, reqs) in inventory.items():
        for r in reqs:
            rows.append(dict(story_id=sid, story=story, req_id=r.req_id, source=r.source, rule=r.rule,
                             auto_verb=r.verb, auto_object=r.object_text, keep='', corrected_verb='',
                             corrected_object=''))
        for k in range(extra_rows):
            rows.append(dict(story_id=sid, story=story, req_id=f'NEW{k + 1}', source='goal', rule='added_by_reviewer',
                             auto_verb='', auto_object='', keep='', corrected_verb='', corrected_object=''))
    pd.DataFrame(rows).to_csv(path, index=False, encoding='utf-8-sig')


def read_inventory_review(path, inventory):
    """Return (reviewed inventory, extraction metrics). Unreviewed stories keep the
    automatic inventory and are counted as unreviewed."""
    rev = pd.read_csv(path, dtype=str).fillna('')
    out, kept, dropped, added, reviewed_stories = {}, 0, 0, 0, set()
    for sid, (story, reqs) in inventory.items():
        sub = rev[rev.story_id == sid]
        decided = sub[sub.keep.str.strip().str.lower().isin(YES | NO) |
                      ((sub.req_id.str.startswith('NEW')) & (sub.corrected_verb.str.strip() + sub.corrected_object.str.strip() != ''))]
        if decided.empty:
            out[sid] = (story, reqs)
            continue
        reviewed_stories.add(sid)
        new = []
        for r in reqs:
            row = sub[sub.req_id == r.req_id]
            decision = row.keep.iloc[0].strip().lower() if len(row) else ''
            if decision in NO:
                dropped += 1
                continue
            kept += 1
            cv, co = (row.corrected_verb.iloc[0], row.corrected_object.iloc[0]) if len(row) else ('', '')
            new.append(requirement_from_text(r.req_id, r.source, cv or r.verb, co or r.object_text, 'reviewed')
                       if (cv or co) else r)
        for _, row in sub[sub.req_id.str.startswith('NEW')].iterrows():
            if (row.corrected_verb + row.corrected_object).strip():
                added += 1
                new.append(requirement_from_text(row.req_id, row.source or 'goal', row.corrected_verb,
                                                 row.corrected_object, 'added_by_reviewer'))
        out[sid] = (story, new)
    metrics = dict(reviewed_stories=len(reviewed_stories), auto_kept=kept, auto_dropped=dropped, added=added,
                   precision=kept / (kept + dropped) if kept + dropped else np.nan,
                   recall=kept / (kept + added) if kept + added else np.nan)
    return out, metrics


def write_match_sample(items, path_sheet, path_key, n, seed):
    """Stratified (model x score band), model-blinded sample of requirement decisions."""
    df = pd.DataFrame(items)
    df['band'] = pd.cut(df.score, [-0.01, 0.3, 0.5, 0.7, 1.01], labels=['<0.3', '0.3-0.5', '0.5-0.7', '>=0.7'])
    groups = list(df.groupby(['model', 'band'], observed=True))
    per = max(1, n // max(1, len(groups)))
    sample = pd.concat([g.sample(min(per, len(g)), random_state=seed) for _, g in groups])
    sample = sample.sample(frac=1, random_state=seed).reset_index(drop=True)
    sample['item_id'] = [f'M{i + 1:04d}' for i in range(len(sample))]
    sample[['item_id', 'story', 'requirement', 'diagram_labels']].assign(human_covered='').to_csv(
        path_sheet, index=False, encoding='utf-8-sig')
    sample[['item_id', 'model', 'temperature', 'run', 'story_id', 'req_id', 'score', 'best_label']].to_csv(path_key, index=False)


def kappa(a, b):
    a, b = np.asarray(a, bool), np.asarray(b, bool)
    po = np.mean(a == b)
    pe = a.mean() * b.mean() + (1 - a.mean()) * (1 - b.mean())
    return (po - pe) / (1 - pe) if pe < 1 else np.nan


def agreement(human, scores, tau):
    auto = scores >= tau
    tp, fp = int(np.sum(auto & human)), int(np.sum(auto & ~human))
    fn, tn = int(np.sum(~auto & human)), int(np.sum(~auto & ~human))
    prec = tp / (tp + fp) if tp + fp else np.nan
    rec = tp / (tp + fn) if tp + fn else np.nan
    return dict(tau=tau, n=len(human), accuracy=(tp + tn) / len(human), precision=prec, recall=rec,
                f1=2 * prec * rec / (prec + rec) if prec and rec else np.nan, kappa=kappa(auto, human))


def validate_matching(annot_path, key_path, tau, grid, seed, n_boot=2000):
    ann = pd.read_csv(annot_path, dtype=str).fillna('')
    key = pd.read_csv(key_path)
    df = key.merge(ann[['item_id', 'human_covered']], on='item_id')
    lab = df.human_covered.str.strip().str.lower()
    df = df[lab.isin(YES | NO)].copy()
    if len(df) < 20:
        return None, None, f'only {len(df)} annotated items; at least 20 needed'
    human = df.human_covered.str.strip().str.lower().isin(YES).to_numpy()
    scores = df.score.to_numpy(float)
    rng = np.random.default_rng(seed)
    rows = []
    for t in sorted(set(grid) | {tau}):
        point = agreement(human, scores, t)
        boots = [agreement(human[i], scores[i], t) for i in
                 (rng.integers(0, len(df), len(df)) for _ in range(n_boot))]
        for k in ('accuracy', 'precision', 'recall', 'f1', 'kappa'):
            vals = np.array([b[k] for b in boots], float)
            point[f'{k}_ci'] = f'[{np.nanpercentile(vals, 2.5):.3f}, {np.nanpercentile(vals, 97.5):.3f}]'
        rows.append(point)
    table = pd.DataFrame(rows)
    # Held-out check: choose the F1-best threshold on one half, evaluate on the other.
    idx = rng.permutation(len(df))
    cal, test = idx[: len(df) // 2], idx[len(df) // 2:]
    best = max(grid, key=lambda t: np.nan_to_num(agreement(human[cal], scores[cal], t)['f1'], nan=-1))
    held = dict(chosen_tau_on_calibration_half=best,
                test_at_chosen=agreement(human[test], scores[test], best),
                test_at_default=agreement(human[test], scores[test], tau))
    return table, held, ''


# ---------------------------------------------------------------------------
# 5. Report
# ---------------------------------------------------------------------------

def make_figures(desc, models, outdir):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    outdir.mkdir(exist_ok=True)
    files = []
    for metric, title, fname in (('rac', 'Requirement Action Coverage (primary)', 'fig1_rac.png'),
                                 ('rac_graded', 'Graded RAC (mean best-match score)', 'fig2_rac_graded.png')):
        sub = desc[(desc.metric == metric) & (desc.temperature != 'all')]
        fig, ax = plt.subplots(figsize=(8, 4.2))
        w = 0.8 / len(G.TEMPS)
        for j, t in enumerate(G.TEMPS):
            s = sub[sub.temperature == t].set_index('model').reindex(models)
            x = np.arange(len(models)) + (j - 1) * w
            ax.bar(x, s['mean'], w, yerr=np.vstack([s['mean'] - s.ci_low, s.ci_high - s['mean']]), capsize=3, label=t)
        ax.set_xticks(np.arange(len(models)), models)
        ax.set_ylim(0, 1.15)
        ax.set_title(title)
        ax.set_ylabel('Mean (95% story-cluster CI)')
        ax.legend(frameon=False, ncol=3, loc='upper center')
        fig.tight_layout()
        fig.savefig(outdir / fname, dpi=150)
        plt.close(fig)
        files.append(fname)
    return files


def build_report(c):
    md, ci = G.md_table, G.ci_cell
    desc, models = c['desc'], c['models']
    L = ['# Requirement Action Coverage (RAC) analysis', '',
         f'Generated by `rac_analysis.py` ({VERSION}) with the shared parser of `ged_analysis.py`. Inputs: ' +
         ', '.join(f'{m} = `{p.name}`' for m, p in c['books']) + '.', '']
    if c['validation_status']:
        L += ['> **Validation status:** ' + c['validation_status'], '']
    L += ['## 1. Requirement inventory', '', md(c['inv_summary']), '',
          'Extraction rules used (goal requirements):', '', md(c['rules']), '']
    if c.get('inv_metrics'):
        m = c['inv_metrics']
        L += [f"Inventory review: {m['reviewed_stories']} stories reviewed; automatic extraction precision "
              f"{m['precision']:.3f} ({m['auto_kept']} kept, {m['auto_dropped']} dropped), recall {m['recall']:.3f} "
              f"({m['added']} requirements added by the reviewer). Scoring uses the reviewed inventory.", '']
    L += ['## 2. Matching validity', '']
    if c.get('match_table') is not None:
        h = c['held']
        L += ['Agreement of automatic coverage decisions with human judgments (bootstrap 95% CIs):', '',
              md(c['match_table'][['tau', 'n', 'accuracy', 'accuracy_ci', 'precision', 'recall', 'f1', 'f1_ci', 'kappa', 'kappa_ci']]), '',
              f"Held-out check: the F1-best threshold on a random calibration half was {h['chosen_tau_on_calibration_half']}; "
              f"on the other half F1 = {h['test_at_chosen']['f1']:.3f} (kappa {h['test_at_chosen']['kappa']:.3f}) at that "
              f"threshold and F1 = {h['test_at_default']['f1']:.3f} (kappa {h['test_at_default']['kappa']:.3f}) at the "
              f"default {c['tau']}.", '']
    else:
        L += ['No human match annotations were supplied, so the accuracy of coverage decisions is unknown. '
              '`match_annotation_sheet.csv` contains a stratified, model-blinded sample to annotate '
              '(column `human_covered`: Y/N); rerun with `--match-annotations`.', '']
    L += ['## 3. Chance baseline', '',
          'Each diagram is also scored against the requirements of a different story (same model and temperature). '
          'False coverage of this kind shows how often generic labels satisfy unrelated requirements.', '',
          md(c['baselines']), '']
    L += ['## 4. Results', '', 'Means with 95% story-cluster bootstrap CIs. RAC = share of goal requirements covered '
          f'(best match ≥ {c["tau"]}); graded RAC = mean best-match score; FCR = share of diagrams covering all goal '
          'requirements; CC = chance-corrected RAC.', '']
    rows = []
    for (m, t), _ in c['diagrams'].groupby(['model', 'temperature'], sort=False):
        row = dict(model=m, temperature=t)
        for metric, name in (('rac', 'RAC'), ('rac_graded', 'Graded RAC'), ('fcr', 'FCR'), ('cc_rac', 'CC RAC')):
            r = desc[(desc.metric == metric) & (desc.model == m) & (desc.temperature == t)].iloc[0]
            row[name] = ci(r)
        rows.append(row)
    rt = pd.DataFrame(rows)
    rt['model'] = pd.Categorical(rt.model, models)
    L += [md(rt.sort_values(['model', 'temperature'])), '']
    t = pd.DataFrame({'model': models})
    for metric, name in (('rac', 'RAC'), ('rac_graded', 'Graded RAC'), ('fcr', 'FCR'), ('cc_rac', 'CC RAC'),
                         ('rac_rationale', 'Rationale coverage (secondary)')):
        s = desc[(desc.metric == metric) & (desc.temperature == 'all')].set_index('model').reindex(models)
        t[name] = [ci(r) for _, r in s.iterrows()]
    L += ['Pooled over temperatures:', '', md(t), '']
    L += ['## 5. Hypothesis tests', '', 'Matched tests on story-level means; Holm within family; Kendall\'s W and '
          'matched rank-biserial r (r > 0: first level higher).', '']
    om = c['omni']
    L += [md(om[[x for x in ['family', 'metric', 'context', 'n_stories', 'chi2', 'df', 'p', 'p_holm', 'kendalls_W'] if x in om]]), '']
    pw = c['pairwise']
    sig = pw[(pw.p_holm < 0.05) & (pw.family == 'models_pooled_over_temperature') & (pw.metric == 'rac')]
    L += [f"{int((pw.p_holm < 0.05).sum())} of {len(pw)} pairwise comparisons significant after Holm "
          "(`tests_pairwise.csv`). Pooled model comparisons on RAC:", '',
          md(sig[['comparison', 'mean_a', 'mean_b', 'mean_diff', 'rank_biserial', 'p_holm']]) if len(sig) else 'None significant.', '']
    g = c['gee_tests']
    L += ['GEE (story clusters, exchangeable, robust SEs, sum-to-zero coding); size-adjusted models add '
          'log(number of candidate labels).', '',
          md(g[[x for x in ['analysis', 'outcome', 'size_adjusted', 'term', 'chi2', 'df', 'p', 'status'] if x in g]]), '']
    L += ['## 6. Sensitivity analyses', '', md(c['sensitivity']), '', 'Pooled Friedman test across models:', '',
          md(c['sens_tests']), '']
    L += ['## Limitations', '',
          '- Requirements are extracted automatically (dependency rules); without the inventory review their precision and recall are unknown.',
          '- Matching is lexical-semantic (WordNet); paraphrases without shared or related words are missed, and generic words can over-match (see the chance baseline).',
          '- Coverage is judged per label; actions spread across several labels, or implied by the flow, are not credited.',
          '- Most stories request one action, so RAC is close to binary per diagram; graded RAC is reported alongside.',
          '- Coverage says nothing about ordering, reachability or correctness of the modelled flow (see DMC/GED/TJS).', '']
    if c.get('figures'):
        L += ['## Figures', ''] + [f'![{f}](figures/{f})' for f in c['figures']] + ['']
    return '\n'.join(L)


METHODOLOGY = r"""# RAC methodology

## Requirement inventory (one per story, shared by all diagrams)
Goal clause = text after "I want / need / would like / wish / expect (to)" up to "so that" / "in order to" /
"so I can"; a leading "be able to" is removed. Rationale ("so that ...") requirements are extracted the same way
but are NOT required (secondary outcome only).
Rules, applied with spaCy en_core_web_sm: clause-level coordination is split into verb phrases when the next
segment is itself a verb phrase; leading verb lists ("create, update, and delete X") are distributed over the
shared object; verb-initial clauses are parsed as "I <clause>"; NP-initial clauses as "I want <clause>" (object
control: "the system to display X", "events to be recorded", "items to be searchable" -> search items), with a
regular-expression fallback "<NP> to [be] <verb>"; wrapper verbs (allow, enable, let, help, know, ensure, ...)
defer to their complement; shared objects are distributed to coordinated verbs; coordinated objects form separate
requirements; pronoun objects are replaced by the verb's prepositional object; intransitive control verbs take
their subject as patient ("items to unlock"); light verbs and verb-less goals yield nominal requirements; a
story with no extractable action falls back to its first noun phrase (flagged). Each requirement = verb lemma +
object head noun + content-word modifiers (WordNet-normalised).

## Candidates
Action labels and decision conditions of the diagram graph (shared GED-2.0 parser).

## Matching
Verb evidence of a label (best over its words): 1.0 same lemma; 0.9 derivationally related noun/adjective of the
same verb (validation, searchable); 0.8 WordNet synonym (first three verb senses) or same group in a documented
user/system perspective table (e.g. view ~ display, receive ~ send/notify/display, submit ~ enter/save). Nominal
requirements need no verb. Object coverage: head noun weight 0.6 and modifiers share 0.4 (head alone 1.0 when
there are no modifiers); exact lemma 1, WordNet noun synonym or shared derivation (recommended ~ recommendation) 0.8. Score = verb evidence × object coverage. Blocks:
an opposite verb in the label (create/delete, approve/reject, ...) without the required verb; a negation mismatch
in action labels. A requirement is covered when its best candidate scores ≥ τ (default 0.5).

## Outcomes
Per diagram: RAC = covered / goal requirements (primary); graded RAC = mean best score; FCR = all covered;
chance-corrected RAC = (RAC − b)/(1 − b) with b the mean RAC of different-story pairs (same model and
temperature, run 1 diagrams vs another story's requirements; identical story pairs for all models); rationale
coverage (secondary). Diagrams without a graph score 0 (primary) or are excluded (sensitivity).

## Validation
`inventory_review_sheet.csv`: reviewers mark each automatic requirement keep Y/N, may correct verb/object, and
add missing requirements (NEW rows). With --inventory-review the reviewed inventory is used and extraction
precision (kept / reviewed) and recall (kept / (kept + added)) are reported.
`match_annotation_sheet.csv`: stratified (model × score band), model-blinded sample of requirement-diagram
decisions with all diagram labels; reviewers enter human_covered Y/N. With --match-annotations (and the key file
written next to it) accuracy, precision, recall, F1 and Cohen's kappa are reported for the threshold grid with
bootstrap CIs, plus a held-out check (threshold chosen on one random half, evaluated on the other).
Thresholds must not be chosen by model ranking. Recommended order: (1) review the inventory, (2) rerun with
--inventory-review, (3) annotate the match sample written by that run, (4) rerun with both files.

## Inference
Story-cluster percentile bootstrap CIs; matched Friedman / Wilcoxon (Pratt) on story-level means in three
families, Holm within family, Kendall's W and matched rank-biserial r; GEE (Gaussian, identity, exchangeable,
robust SEs, story clusters, sum-to-zero coding) for model, temperature and interaction, with and without
log(number of candidate labels). Sensitivity: τ ∈ {0.4, 0.6, 0.7}; no perspective table; action labels only;
failures excluded; graded RAC.
"""


# ---------------------------------------------------------------------------
# 6. Self-test
# ---------------------------------------------------------------------------

def self_test():
    def goal(story):
        return [(r.verb, r.head, r.modifiers) for r in story_requirements(story)[0] if r.source == 'goal']
    assert goal('As a manager, I want to create, update, and delete archival descriptions, so that x.') == [
        ('create', 'description', ('archival',)), ('update', 'description', ('archival',)),
        ('delete', 'description', ('archival',))]
    assert [g[0] for g in goal('As a dev, I want to detect cheating, notify offenders, and suspend accounts, so that x.')] == [
        'detect', 'notify', 'suspend']
    assert goal('As a user, I want to record checksums for master files, so that x.')[0][:2] == ('record', 'checksum')
    assert goal('As a user, I want the system to display the most recent year, so that x.')[0][:2] == ('display', 'year')
    assert goal('As a DPC, I want events to be recorded when a publication is published, so that x.')[0][:2] == ('record', 'event')
    assert goal('As staff, I want digital items to be searchable within our system, so that x.')[0][:2] == ('search', 'item')
    assert goal('As an admin, I want to allow students to exceed credit limits, so that they are rewarded.')[0][:2] == ('exceed', 'limit')
    reqs = story_requirements('As a user, I want to reserve a book, so that I can maintain accurate records.')[0]
    assert [r.source for r in reqs] == ['goal', 'rationale']
    req = requirement_from_text('G1', 'goal', 'view', 'account balance')
    C = lambda *labels: [dict(node=i, type='action', label=l, words=words(l)) for i, l in enumerate(labels)]
    assert best_match(req, C('Display account balance'))['score'] == 0.8               # perspective
    assert best_match(req, C('View account balance'))['score'] == 1.0
    assert best_match(req, C('Delete account'))['score'] == 0.0
    assert best_match(requirement_from_text('G1', 'goal', 'validate', 'payment'), C('Payment validation'))['score'] == 0.9
    assert best_match(requirement_from_text('G1', 'goal', 'create', 'account'), C('Delete account'))['score'] == 0.0
    no_persp = best_match(req, C('Display account balance'), use_perspective=False)['score']
    assert no_persp == 0.0
    r = coverage([req, requirement_from_text('G2', 'goal', 'reserve', 'book')], C('View account balance'), 0.5)
    assert r['rac'] == 0.5 and r['fcr'] == 0.0 and abs(r['rac_graded'] - 0.5) < 1e-12
    assert kappa([1, 1, 0, 0], [1, 1, 0, 0]) == 1.0
    a = agreement(np.array([True, True, False, False]), np.array([0.9, 0.2, 0.6, 0.1]), 0.5)
    assert a['precision'] == 0.5 and a['recall'] == 0.5 and a['accuracy'] == 0.5
    print('Self-tests passed')


# ---------------------------------------------------------------------------
# 7. Main pipeline
# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--input', action='append', help='MODEL=WORKBOOK (repeat)')
    ap.add_argument('--ged-module', default=str(Path(__file__).resolve().parent / 'ged_analysis.py'))
    ap.add_argument('--spacy-model', default='en_core_web_sm')
    ap.add_argument('--sheet', default='auto')
    ap.add_argument('--output', default='rac_results')
    ap.add_argument('--tau', type=float, default=0.5)
    ap.add_argument('--grid', type=float, nargs='+', default=[0.4, 0.5, 0.6, 0.7])
    ap.add_argument('--baseline-pairs', type=int, default=300)
    ap.add_argument('--annotation-sample', type=int, default=300)
    ap.add_argument('--inventory-review', help='Filled inventory_review_sheet.csv')
    ap.add_argument('--match-annotations', help='Filled match_annotation_sheet.csv')
    ap.add_argument('--match-key', help='match_annotation_key.csv (default: next to the annotations)')
    ap.add_argument('--bootstrap', type=int, default=2000)
    ap.add_argument('--seed', type=int, default=2026)
    ap.add_argument('--no-figures', action='store_true')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    ged_path = load_resources(args.ged_module, args.spacy_model)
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
    TEMPS, tau = G.TEMPS, args.tau

    d = pd.concat([G.load_book(p, m, args.sheet) for m, p in books], ignore_index=True)
    if any(set(d[d.model == m].story_id) != set(d[d.model == models[0]].story_id) for m in models):
        raise ValueError('Workbooks contain different story sets')

    # -- inventory ------------------------------------------------------------------
    inventory, inv_errors = {}, {}
    for sid, story in d.drop_duplicates('story_id')[['story_id', 'story']].itertuples(index=False):
        reqs, err = story_requirements(story)
        inventory[sid] = (story, reqs)
        if err:
            inv_errors[sid] = err
    write_inventory_sheet(inventory, out / 'inventory_review_sheet.csv')
    pd.DataFrame([dict(story_id=sid, story=st, **asdict(r)) for sid, (st, rs) in inventory.items() for r in rs]
                 ).to_csv(out / 'requirements_automatic.csv', index=False)
    inv_metrics = None
    if args.inventory_review:
        inventory, inv_metrics = read_inventory_review(args.inventory_review, inventory)
        pd.DataFrame([dict(story_id=sid, story=st, **asdict(r)) for sid, (st, rs) in inventory.items() for r in rs]
                     ).to_csv(out / 'requirements_reviewed.csv', index=False)
    goal_reqs = {sid: [r for r in rs if r.source == 'goal'] for sid, (_, rs) in inventory.items()}
    rat_reqs = {sid: [r for r in rs if r.source == 'rationale'] for sid, (_, rs) in inventory.items()}

    # -- diagrams ---------------------------------------------------------------------
    print('Scoring diagrams ...', flush=True)
    graphs, rows, items = {}, [], []
    for r in d.itertuples():
        key = (r.model, r.story_id, r.temperature, r.run)
        g, err, _, _ = G.parse_diagram(r.source)
        graphs[key] = g
        reqs = goal_reqs[r.story_id]
        rec = dict(model=r.model, story_id=r.story_id, temperature=r.temperature, run=r.run, excel_row=r.excel_row,
                   n_requirements=len(reqs), failure=g is None, failure_reason=err)
        if g is None or not reqs:
            rows.append(rec)
            continue
        cand = candidates(g)
        cand_act = [c for c in cand if c['type'] == 'action']
        best = [best_match(q, cand) for q in reqs]
        sc = np.array([b['score'] for b in best])
        rec.update(n_candidates=len(cand), rac=float(np.mean(sc >= tau)), rac_graded=float(sc.mean()),
                   fcr=float(np.all(sc >= tau)),
                   rac_no_perspective=float(np.mean([best_match(q, cand, False)['score'] >= tau for q in reqs])),
                   rac_actions_only=float(np.mean([best_match(q, cand_act)['score'] >= tau for q in reqs])))
        for t in args.grid:
            rec[f'rac_tau_{t:g}'] = float(np.mean(sc >= t))
        if rat_reqs[r.story_id]:
            rec['rac_rationale'] = float(np.mean([best_match(q, cand)['score'] >= tau for q in rat_reqs[r.story_id]]))
        labels = ' | '.join(c['label'] for c in cand)
        for q, b in zip(reqs, best):
            items.append(dict(model=r.model, temperature=r.temperature, run=r.run, story_id=r.story_id,
                              story=r.story, req_id=q.req_id, requirement=f'{q.verb} {q.object_text}'.strip(),
                              diagram_labels=labels, score=b['score'], best_label=b['label']))
        rows.append(rec)
    dg = pd.DataFrame(rows)
    sens_cols = ['rac', 'rac_graded', 'fcr', 'rac_no_perspective', 'rac_actions_only'] + [f'rac_tau_{t:g}' for t in args.grid]
    for col in sens_cols + ['rac_rationale', 'n_candidates']:
        if col not in dg:
            dg[col] = np.nan
    dg['rac_sens'] = dg.rac.where(~dg.failure)
    for col in sens_cols:
        dg[col] = dg[col].where(~dg.failure, 0.0)
    dg = dg[dg.n_requirements > 0].copy()            # stories without a goal requirement: no denominator
    dg['denom'] = dg.n_candidates.fillna(1).clip(lower=1)
    pd.DataFrame(items).to_csv(out / 'requirement_matches.csv', index=False)
    write_match_sample(items, out / 'match_annotation_sheet.csv', out / 'match_annotation_key.csv',
                       args.annotation_sample, args.seed)

    # -- chance baseline -------------------------------------------------------------------
    stories = sorted(dg.story_id.unique())
    base_pairs = set()
    while len(base_pairs) < min(args.baseline_pairs, len(stories) * (len(stories) - 1)):
        a, b = rng.choice(len(stories), 2, replace=False)
        base_pairs.add((stories[a], stories[b]))
    brows = []
    for m in models:
        for t in TEMPS:
            for a, b in sorted(base_pairs):
                g = graphs[(m, a, t, 1)]
                if g is None:
                    continue
                cov = coverage(goal_reqs[b], candidates(g), tau)
                brows.append(dict(model=m, temperature=t, diagram_story=a, requirement_story=b, **cov))
    base = pd.DataFrame(brows)
    baselines = []
    for (m, t), g in base.groupby(['model', 'temperature'], sort=False):
        same = dg[(dg.model == m) & (dg.temperature == t) & ~dg.failure]
        baselines.append(dict(model=m, temperature=t, n_pairs=len(g), baseline_rac=g.rac.mean(),
                              baseline_graded=g.rac_graded.mean(), auc_graded=G.auc(same.rac_graded, g.rac_graded)))
    baselines = pd.DataFrame(baselines)
    bl = baselines.set_index(['model', 'temperature']).baseline_rac
    b = np.array([bl.get((r.model, r.temperature), np.nan) for r in dg.itertuples()])
    dg['cc_rac'] = (dg.rac - b) / (1 - b)

    # -- validation ----------------------------------------------------------------------------
    match_table = held = None
    status = []
    if args.match_annotations:
        key = args.match_key or str(Path(args.match_annotations).resolve().parent / 'match_annotation_key.csv')
        match_table, held, msg = validate_matching(args.match_annotations, key, tau, args.grid, args.seed)
        if msg:
            status.append('match annotations unusable: ' + msg)
        else:
            match_table.to_csv(out / 'matching_validation.csv', index=False)
    if inv_metrics is None:
        status.append('the requirement inventory has not been reviewed by a human (precision/recall unknown)')
    elif inv_metrics['reviewed_stories'] < len(inventory):
        status.append(f"the inventory was reviewed for only {inv_metrics['reviewed_stories']} of {len(inventory)} stories")
    if match_table is None:
        status.append('coverage decisions have not been checked against human judgments (accuracy unknown)')
    validation_status = ('UNVALIDATED: ' + '; '.join(status) + '. Fill in and pass back the annotation sheets '
                         'written to the output folder before interpreting absolute RAC levels.') if status else ''

    # -- statistics ----------------------------------------------------------------------------
    story_index = {s: i for i, s in enumerate(stories)}
    W = rng.multinomial(len(stories), np.full(len(stories), 1 / len(stories)), size=args.bootstrap)
    metrics = sens_cols + ['rac_sens', 'cc_rac', 'rac_rationale']
    desc = pd.concat([G.cluster_bootstrap_means(dg, mt, ['model', 'temperature'], story_index, W) for mt in metrics] +
                     [G.cluster_bootstrap_means(dg, mt, ['model'], story_index, W).assign(temperature='all')
                      for mt in metrics], ignore_index=True)
    omni, pairwise = G.run_matched_tests(dg, models, ['rac', 'rac_graded', 'cc_rac'])
    gt = []
    for outcome, label in (('rac', 'primary'), ('rac_graded', 'secondary'), ('cc_rac', 'secondary'),
                           ('rac_sens', 'sensitivity'), ('rac_no_perspective', 'sensitivity'),
                           ('rac_actions_only', 'sensitivity')):
        gt.append(G.gee_models(dg, outcome, label)[0])
    gee_tests = pd.concat(gt, ignore_index=True)
    sens_defs = ([('rac', f'Primary (τ={tau:g})')] + [(f'rac_tau_{t:g}', f'τ = {t:g}') for t in args.grid if t != tau] +
                 [('rac_no_perspective', 'No perspective table'), ('rac_actions_only', 'Action labels only'),
                  ('rac_sens', 'Failures excluded'), ('rac_graded', 'Graded RAC')])
    sens = pd.DataFrame({'model': models})
    st = []
    for metric, name in sens_defs:
        s = desc[(desc.metric == metric) & (desc.temperature == 'all')].set_index('model').reindex(models)
        sens[name] = [G.ci_cell(r) for _, r in s.iterrows()]
        st.append(G.matched_family(dg, metric, 'model', models, 'sensitivity')[0])
    sens_tests = pd.concat(st, ignore_index=True)[['metric', 'n_stories', 'chi2', 'df', 'p', 'kendalls_W']]

    allreq = [r for rs in goal_reqs.values() for r in rs]
    inv_summary = pd.DataFrame([dict(
        stories=len(inventory), stories_without_goal_requirement=sum(1 for v in goal_reqs.values() if not v),
        goal_requirements=len(allreq), median_per_story=float(np.median([len(v) for v in goal_reqs.values()])),
        max_per_story=max(len(v) for v in goal_reqs.values()),
        verb_only=sum(1 for r in allreq if r.verb and not r.head), nominal=sum(1 for r in allreq if not r.verb),
        fallback=sum(1 for r in allreq if 'fallback' in r.rule),
        rationale_requirements=sum(len(v) for v in rat_reqs.values()))])
    rules = pd.Series([r.rule.rstrip(';') or 'direct' for r in allreq]).value_counts().rename_axis('rule').reset_index(name='count')

    dg.to_csv(out / 'diagram_scores.csv', index=False)
    base.to_csv(out / 'baseline_pairs.csv', index=False)
    baselines.to_csv(out / 'baselines.csv', index=False)
    desc.to_csv(out / 'descriptives.csv', index=False)
    omni.to_csv(out / 'tests_omnibus.csv', index=False)
    pairwise.to_csv(out / 'tests_pairwise.csv', index=False)
    gee_tests.to_csv(out / 'gee_wald_tests.csv', index=False)
    sens.to_csv(out / 'sensitivity.csv', index=False)
    (out / 'methodology.md').write_text(METHODOLOGY, encoding='utf-8')
    figures = [] if args.no_figures else make_figures(desc, models, out / 'figures')
    report = build_report(dict(desc=desc, models=models, books=books, diagrams=dg, inv_summary=inv_summary,
                               rules=rules, inv_metrics=inv_metrics, match_table=match_table, held=held, tau=tau,
                               baselines=baselines, omni=omni, pairwise=pairwise, gee_tests=gee_tests,
                               sensitivity=sens, sens_tests=sens_tests, figures=figures,
                               validation_status=validation_status))
    (out / 'report.md').write_text(report, encoding='utf-8')
    import scipy
    import spacy
    import nltk
    meta = dict(version=VERSION, script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                ged_module=str(ged_path), ged_module_sha256=hashlib.sha256(ged_path.read_bytes()).hexdigest(),
                inputs=[dict(model=m, path=str(p.resolve()), sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for m, p in books],
                options=vars(args), spacy_model=NLP.meta.get('name'), spacy_model_version=NLP.meta.get('version'),
                wordnet_version=WN.get_version(), perspective_table=[sorted(g) for g in PERSPECTIVE],
                validated=dict(inventory=inv_metrics is not None, matching=match_table is not None),
                versions=dict(python=platform.python_version(), numpy=np.__version__, pandas=pd.__version__,
                              scipy=scipy.__version__, spacy=spacy.__version__, nltk=nltk.__version__))
    (out / 'run_metadata.json').write_text(json.dumps(meta, indent=2, default=str), encoding='utf-8')
    summary = desc[(desc.temperature == 'all') & desc.metric.isin(['rac', 'rac_graded', 'cc_rac'])]
    print(summary.pivot(index='model', columns='metric', values='mean').reindex(models).round(3).to_string())
    if validation_status:
        print(validation_status)
    print(f'Report: {(out / "report.md").resolve()}')


if __name__ == '__main__':
    main()
