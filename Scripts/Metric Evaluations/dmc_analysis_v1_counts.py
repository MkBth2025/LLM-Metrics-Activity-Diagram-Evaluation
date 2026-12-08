#!/usr/bin/env python3
"""Automatic DMC: consistency of selected PlantUML source control constructs.

Decision = if/elseif (also else if); merge = endif (also end if).
Fork = fork opener; join = end fork (also endfork). end merge is auxiliary.
Loops/switches/jumps are outside these selected counters. These are source-level
construct counts, not verified semantic UML nodes or rendering validity checks.

Arrow labels, actions, comments and notes are shielded from control recognition.
Warnings do not exclude countable text. Errors exclude only missing/ambiguous
source, unresolved executable preprocessing, or unclosed lexical text regions.
Unbalanced control structures produce warnings; visible source counts remain
usable for this source-level reproducibility metric, even if rendering fails.
No control closures, nodes or branches are invented to repair the source.

Install: pip install numpy pandas scipy openpyxl
Run: python dmc_analysis_revised.py --input GPT=UserStories_Chatgpt.xlsx
Repeat --input MODEL=WORKBOOK for more models. Auto sheet prefers Reordered.
Check: python dmc_analysis_revised.py --self-test
"""
from __future__ import annotations
import argparse
import hashlib
import json
import platform
import re
from pathlib import Path
import numpy as np
import pandas as pd
from scipy import stats

TEMPS = ('T 0.0', 'T 0.5', 'T 1.0')
TYPES = ('decision', 'merge', 'fork', 'join')
# Selected source constructs include the equivalent endif/end if and end fork/endfork aliases.
# 'end merge' is valid PlantUML; audit it separately from synchronizing joins.


def scan_detailed(text):
    """Count visible selected constructs; errors block, warnings do not.

    Balanced control flow and rendering validity are separate from source-level
    counts. Unsupported flow (goto/switch/etc.) does not prevent counting visible
    if/fork constructs. Unresolved preprocessing or lexical ambiguity does.
    """
    counts = dict.fromkeys(TYPES, 0)
    aux = dict.fromkeys(('end_merge','elseif','while','repeat','detach','kill',
                         'break','explicit_join','else_if_alias','end_if_alias',
                         'endfork_alias','other_control'), 0)
    errors, warnings = [], []
    if not isinstance(text,str) or not text.strip():
        return counts,aux,['MISSING_DIAGRAM'],warnings
    lines=text.splitlines()
    i=0;tail=None;inside=False;starts=ends=0;stack=[]
    block=None;block_line=0;comment_end=None;style_depth=0
    aliases={'note':{'end note','endnote'},'legend':{'end legend','endlegend'},'style':{'</style>'}}
    selected=re.compile(r'\b(?:if\s*\(|elseif\s*\(|else\s+if\s*\(|endif\b|end\s+if\b|fork\b|endfork\b|end\s+(?:fork|merge)\b)',re.I)

    def warning(code,ln):
        warnings.append(f'{code}:{ln}')

    def open_control(kind,ln):
        stack.append(dict(kind=kind,line=ln,else_seen=False))

    def close_control(kind,ln):
        # Warnings describe source balance, not count reliability or PlantUML
        # validity; engines allow some implicit closures after terminations.
        if stack and stack[-1]['kind']==kind:
            stack.pop()
        else:
            warning('UNMATCHED_'+kind.upper()+'_CLOSURE',ln)

    def read_parens(s,ln):
        """Balanced header, including multiline/nested conditions and quotes."""
        nonlocal i
        s=s.lstrip()
        if not s.startswith('('):
            errors.append(f'AMBIGUOUS_CONTROL_HEADER:{ln}')
            return '', ''
        level=0;quoted=False;escaped=False;parts=[]
        while True:
            for k,c in enumerate(s):
                parts.append(c)
                if escaped:
                    escaped=False;continue
                if c=='\\':
                    escaped=True;continue
                if c=='"':
                    quoted=not quoted;continue
                if quoted:continue
                if c=='(':level+=1
                elif c==')':
                    level-=1
                    if level==0:return ''.join(parts),s[k+1:].strip()
            i+=1
            boundary = i<len(lines) and re.match(r'^\s*@(?:start|end)uml\b',lines[i],re.I)
            if i>=len(lines) or boundary:
                if boundary: i-=1  # leave the delimiter for the outer loop
                errors.append(f'UNTERMINATED_CONTROL_HEADER:{ln}')
                return ''.join(parts),''
            parts.append('\n');s=lines[i]

    def action_end(s):
        # HTML entities contain semicolons that are part of the label.
        p=0
        while p<len(s):
            entity=re.match(r'&(?:#\d+|#x[0-9a-f]+|[a-z][a-z0-9]*);',s[p:],re.I)
            if entity:p+=entity.end();continue
            if s[p]==';':return p
            p+=1
        return -1

    def read_action(s,ln):
        nonlocal i
        while True:
            end=action_end(s)
            if end>=0:return s[end+1:].strip()
            i+=1
            boundary = i<len(lines) and re.match(r'^\s*@(?:start|end)uml\b',lines[i],re.I)
            if i>=len(lines) or boundary:
                if boundary: i-=1  # leave the delimiter for the outer loop
                errors.append(f'UNTERMINATED_ACTIVITY:{ln}')
                return ''
            s=lines[i]

    def guard_tail(s,ln):
        # Remove only recognized header/guard syntax. The remainder may contain
        # real inline activities or control commands and is processed normally.
        m=re.match(r'^(then|is|equals|not)\b',s,re.I)
        if m:
            s=s[m.end():].strip()
            if s.startswith('('):_,s=read_parens(s,ln)
            if re.match(r'^then\b',s,re.I):s=re.sub(r'^then\b','',s,count=1,flags=re.I).strip()
        return s

    while i<len(lines):
        s=lines[i].strip() if tail is None else tail.strip()
        tail=None;ln=i+1
        if block:
            if s.lower() in aliases.get(block,{'end '+block}):block=None
            i+=1;continue
        if comment_end:
            p=s.find(comment_end)
            if p<0:i+=1;continue
            s=s[p+len(comment_end):].strip();comment_end=None
        if not s or s.startswith(('```',"'",'//')):
            i+=1;continue
        # Comments outside labels. Text after inline comments is retained.
        if s.startswith(("/'",'/*')):
            comment_end="'/" if s.startswith("/'") else '*/'
            p=s.find(comment_end,2)
            if p>=0:
                tail=s[p+2:];comment_end=None;continue
            i+=1;continue
        if not inside:
            if re.match(r'^@startuml\b',s,re.I):
                starts+=1;inside=True
                if starts>1:errors.append(f'MULTIPLE_UML_BLOCKS:{ln}')
                # Optional diagram name is metadata, not a control command.
            else:warning('IGNORED_OUTSIDE_UML',ln)
            i+=1;continue
        if re.match(r'^@enduml\b',s,re.I):
            ends+=1;inside=False;i+=1;continue
        if re.match(r'^@startuml\b',s,re.I):
            starts+=1;errors.append(f'NESTED_UML_BLOCK:{ln}');i+=1;continue
        if style_depth:
            style_depth+=s.count('{')-s.count('}')
            i+=1;continue
        if re.match(r'^<style>',s,re.I):
            if not re.search(r'</style>',s,re.I):block='style';block_line=ln
            i+=1;continue
        if re.match(r'^(?:floating\s+)?note\b',s,re.I):
            if ':' not in s:block='note';block_line=ln
            i+=1;continue
        if re.match(r'^(legend|title|caption|header|footer)\b',s,re.I):
            name=s.split()[0].lower()
            if name=='legend' or s.lower()==name:block=name;block_line=ln
            i+=1;continue
        if re.match(r'^skinparam\b',s,re.I):
            style_depth=max(0,s.count('{')-s.count('}'));i+=1;continue
        if re.match(r'^(hide|show|scale|autonumber)\b',s,re.I):
            i+=1;continue
        if s.startswith('!'):
            if re.match(r'^!(?:pragma|theme)\b',s,re.I):warning('PRESENTATION_DIRECTIVE_IGNORED',ln)
            else:errors.append(f'UNRESOLVED_PREPROCESSOR:{ln}:{s[:60]}')
            i+=1;continue
        # Actions are opaque text, even if their labels contain control words.
        if s.startswith(':') or re.match(r'^#[\w/\\.-]+:',s):
            tail=read_action(s,ln)
            if not tail:i+=1;tail=None
            continue
        # Alias attached to an activity. Alias content is outside this count.
        m=re.match(r'^[\w.-]+:\s*(?=:)',s)
        if m:
            warning('ACTIVITY_ALIAS_OUTSIDE_SCOPE',ln);tail=s[m.end():];continue
        # Colored/uncolored swimlane switches are presentation metadata.
        m=re.match(r'^(?:#[\w]+\s*)?\|(?:#[^|]+\|)?[^|]+\|(?:\s*#[\w]+)?',s)
        if m:tail=s[m.end():];continue
        # Arrows/connector text NEVER enter generic semicolon/control checks.
        m=re.match(r'^(?:[-.]+(?:\[[^\]]*\])?(?:(?:left|right|up|down)[-.]*)?[-.]*>|<[-.]+)',s,re.I)
        if m:
            rest=s[m.end():].strip()
            if rest.startswith(':'):tail=rest;continue
            # A recognized inline header after an empty arrow is executable.
            if re.match(r'^(?:if\s*\(.*\)\s*(?:then|is|equals)|fork\b)',rest,re.I):
                tail=rest;continue
            if ';' in rest:tail=rest.split(';',1)[1]
            else:
                if rest:warning('ARROW_LABEL_WITHOUT_SEMICOLON',ln)
                i+=1
            continue
        # Connector circles are unrelated to the selected if/fork constructs.
        if s.startswith('('):
            _,tail=read_parens(s,ln);warning('CONNECTOR_OUTSIDE_SCOPE',ln);continue
        if s[0] in '{};':tail=s[1:];continue
        if re.match(r'^(partition|package|rectangle|group)\b',s,re.I):
            tail=s.split('{',1)[1] if '{' in s else None
            if tail is None:i+=1
            continue
        # These constructs do not create selected if/fork counters. Their
        # labels and jump targets are opaque; do not infer workflow semantics.
        if re.match(r'^(?:goto|label|as)\b',s,re.I):
            aux['other_control']+=1;warning('FLOW_METADATA_OUTSIDE_SCOPE',ln);i+=1;continue
        if re.match(r'^back(?:ward|\s+to)\s*:',s,re.I):
            warning('BACKWARD_ACTIVITY_OUTSIDE_SCOPE',ln);tail=s[s.index(':'):];continue
        if re.match(r'^back\s+to\s*:',s,re.I):tail=s[s.index(':'):];continue
        if re.match(r'^(switch|case)\b',s,re.I):
            aux['other_control']+=1;warning('OTHER_CONTROL_OUTSIDE_SCOPE',ln)
            rest=re.sub(r'^(switch|case)\b','',s,count=1,flags=re.I).strip()
            if rest.startswith('('):_,tail=read_parens(rest,ln)
            else:tail=None;i+=1
            continue
        if re.match(r'^(split(?:\s+again)?|end\s+(?:split|group)|endswitch)\b',s,re.I):
            aux['other_control']+=1;warning('OTHER_CONTROL_OUTSIDE_SCOPE',ln)
            m=re.match(r'^(split(?:\s+again)?|end\s+(?:split|group)|endswitch)\b',s,re.I)
            tail=s[m.end():];continue
        # All known header text is consumed before processing any inline tail.
        m=re.match(r'^(else\s+if|elseif|if|while|repeat\s*while)\s*(?=\()',s,re.I)
        if m:
            word=re.sub(r'\s+',' ',m[1].lower());_,rest=read_parens(s[m.end():],ln)
            if word in {'if','elseif','else if'}:
                counts['decision']+=1
                if word=='if':open_control('if',ln)
                else:
                    aux['elseif']+=1;aux['else_if_alias']+=int(word=='else if')
                    if not stack or stack[-1]['kind']!='if':warning('UNMATCHED_ELSEIF',ln)
            elif word=='while':aux['while']+=1;open_control('while',ln)
            else:close_control('repeat',ln)
            rest=guard_tail(rest,ln)
            # repeat ... is (...) not (...) has a second exit-label field.
            if re.match(r'^not\b',rest,re.I):rest=guard_tail(rest,ln)
            tail=rest;continue
        m=re.match(r'^(end\s+fork|endfork|end\s+merge|end\s+if|endif|fork\s+again|endwhile|else|fork|repeat|join|detach|kill|break|start|stop|end)\b',s,re.I)
        if m:
            word=' '.join(m[1].lower().split());rest=s[m.end():].strip()
            if word in {'endif','end if'}:
                counts['merge']+=1;aux['end_if_alias']+=int(word=='end if');close_control('if',ln)
            elif word=='else':
                if stack and stack[-1]['kind']=='if':
                    if stack[-1]['else_seen']:warning('DUPLICATE_ELSE',ln)
                    stack[-1]['else_seen']=True
                else:warning('UNMATCHED_ELSE',ln)
                if rest.startswith('('):_,rest=read_parens(rest,ln)
            elif word=='fork':counts['fork']+=1;open_control('fork',ln)
            elif word=='fork again':
                if not stack or stack[-1]['kind']!='fork':warning('UNMATCHED_FORK_AGAIN',ln)
            elif word in {'end fork','endfork'}:
                counts['join']+=1;aux['endfork_alias']+=int(word=='endfork');close_control('fork',ln)
            elif word=='end merge':aux['end_merge']+=1;close_control('fork',ln)
            elif word=='repeat':aux['repeat']+=1;open_control('repeat',ln)
            elif word=='endwhile':
                close_control('while',ln)
                if rest.startswith('('):_,rest=read_parens(rest,ln)
            elif word in {'detach','kill','break'}:aux[word]+=1
            elif word=='join':aux['explicit_join']+=1;warning('EXPLICIT_JOIN_OUTSIDE_DEFINITION',ln)
            # stop/end terminate source flows but do not change selected counts.
            tail=rest;continue
        # A selected keyword on an unrecognized executable line is ambiguous;
        # other unknown text cannot silently supply selected construct counts.
        if selected.search(s):errors.append(f'AMBIGUOUS_SELECTED_CONTROL:{ln}:{s[:70]}')
        else:warning('NONCONTROL_TEXT_OUTSIDE_SCOPE',ln)
        i+=1
    if starts!=1 or ends!=1:errors.append(f'UML_DELIMITERS:{starts}/{ends}')
    if comment_end:errors.append('UNCLOSED_BLOCK_COMMENT')
    if block:errors.append(f'UNCLOSED_TEXT_BLOCK_{block.upper()}:{block_line}')
    if style_depth:errors.append('UNCLOSED_PRESENTATION_BLOCK')
    for item in stack:warning('UNCLOSED_'+item['kind'].upper(),item['line'])
    return counts,aux,list(dict.fromkeys(errors)),list(dict.fromkeys(warnings))


def scan(text):
    """Backward-compatible three-value API: flags are blocking count errors."""
    counts,aux,errors,warnings=scan_detailed(text)
    return counts,aux,errors


def alpha(a, b):
    """Krippendorff ratio alpha, complete two-run units, no external package.

    Observed disagreement is the mean within-unit ordered-pair distance.
    Expected disagreement uses all distinct ordered pairs of pooled values.
    Ratio delta squared = ((x-y)/(x+y))**2, with 0/0 defined as zero.
    """
    a, b = np.asarray(a, float), np.asarray(b, float)
    good = np.isfinite(a) & np.isfinite(b)
    a, b = a[good], b[good]
    if len(a) < 2: return np.nan
    values = np.r_[a, b]
    if np.all(values == values[0]): return np.nan
    def dist(x, y):
        denom = x+y
        return np.divide((x-y)**2, denom**2,
                         out=np.zeros(np.broadcast_shapes(x.shape,y.shape)), where=denom!=0)
    observed = float(np.mean(dist(a,b)))
    matrix = dist(values[:,None],values[None,:])
    expected = float(matrix.sum() / (len(values)*(len(values)-1)))
    return 1-observed/expected if expected > 0 else np.nan


def holm(ps):
    ps = np.asarray(ps, float)
    if not np.isfinite(ps).all() or np.any((ps < 0) | (ps > 1)):
        raise ValueError('Holm requires finite p-values in [0,1]')
    order = np.argsort(ps); out = np.full(len(ps), np.nan); prev = 0
    for k, i in enumerate(order):
        prev = max(prev, min(1., (len(ps)-k)*ps[i])); out[i] = prev
    return out


def paired_wilcoxon(a, b):
    a, b = np.asarray(a), np.asarray(b)
    if len(a) < 2: return np.nan
    if np.array_equal(a, b): return 1.0
    return float(stats.wilcoxon(a, b, zero_method='wilcox', alternative='two-sided').pvalue)


def summarize_pairs(pair):
    result = []
    for (model, temp), g in pair.groupby(['model','temperature'], sort=False):
        record = {'model':model,'temperature':temp,'n_pairs':len(g)}
        same = np.ones(len(g), bool); delta = np.zeros(len(g), float)
        for kind in TYPES:
            a, b = g[f'{kind}_run1'].to_numpy(), g[f'{kind}_run2'].to_numpy()
            same &= a == b; delta += np.abs(a-b)
            record[f'{kind}_alpha'] = alpha(a,b)
            record[f'{kind}_EMR'] = float(np.mean(a == b))
            record[f'{kind}_MAD'] = float(np.mean(np.abs(a-b)))
            record[f'{kind}_run_shift_p'] = paired_wilcoxon(a,b)
        available=[k for k in TYPES if np.isfinite(record[f'{k}_run_shift_p'])]
        record['n_run_shift_tests'] = len(available)
        for kind in TYPES: record[f'{kind}_run_shift_p_holm'] = np.nan
        for kind, adjusted in zip(available, holm([record[f'{k}_run_shift_p'] for k in available])):
            record[f'{kind}_run_shift_p_holm'] = adjusted
        record['EMR_all_four'] = float(np.mean(same))
        record['MAD_sum_four'] = float(np.mean(delta))
        # Pooled alpha is deliberately omitted: categories are not exchangeable.
        result.append(record)
    columns=['model','temperature','n_pairs',*[f'{k}_{suffix}' for k in TYPES for suffix in ('alpha','EMR','MAD','run_shift_p','run_shift_p_holm')],'n_run_shift_tests','EMR_all_four','MAD_sum_four']
    return pd.DataFrame(result).reindex(columns=columns)


def load_book(path, model, strict=False, sheet='auto'):
    book=pd.ExcelFile(path)
    selected=('Reordered' if 'Reordered' in book.sheet_names else book.sheet_names[0]) if sheet=='auto' else sheet
    df = pd.read_excel(book, sheet_name=selected, dtype=object)
    expected = ['User Story', *TEMPS]
    missing = set(expected)-set(df.columns)
    if missing: raise ValueError(f'{path}: missing columns {sorted(missing)}')
    if len(df) % 2: raise ValueError(f'{path}: odd number of rows ({len(df)})')
    if len(df) == 0: raise ValueError(f'{path}: empty workbook')
    # Pair identity is based on exact story text. No run identifiers are
    # present, so independent generation cannot be verified from this file.
    rows = []; problems = []
    seen = set()
    for i in range(0, len(df), 2):
        s1, s2 = df.iloc[i]['User Story'], df.iloc[i+1]['User Story']
        if not isinstance(s1,str) or not s1.strip() or s1 != s2:
            raise ValueError(f'{path}: story mismatch/missing in rows {i+2},{i+3}')
        if s1 in seen: raise ValueError(f'{path}: duplicate story across pairs at row {i+2}')
        seen.add(s1)
        sid = hashlib.sha256(s1.encode('utf-8')).hexdigest()
        for t in TEMPS:
            for run, ix in ((1,i),(2,i+1)):
                diagram = df.iloc[ix][t]
                counts, aux, flags, warnings = scan_detailed(diagram)
                if flags: problems.append({'model':model,'story_id':sid,'temperature':t,
                                            'run':run,'excel_row':ix+2,'flags':' | '.join(flags)})
                rows.append({'model':model,'story_id':sid,'story':s1,
                             'temperature':t,'run':run,'excel_row':ix+2,'sheet':selected,
                             'diagram':diagram if isinstance(diagram,str) else '',
                             'diagram_sha256':hashlib.sha256(diagram.encode()).hexdigest() if isinstance(diagram,str) else '',
                             'flags':' | '.join(flags),'warnings':' | '.join(warnings),'valid':not flags,
                             'countable':not flags,
                             **counts, **{f'aux_{k}':v for k,v in aux.items()}})
    if strict and problems:
        raise ValueError(f'{path}: {len(problems)} flagged diagrams. See audit output (run without --strict).')
    return pd.DataFrame(rows), pd.DataFrame(problems)


def make_pairs(diagrams):
    keys = ['model','story_id','temperature']
    records=[]
    for key, g in diagrams.groupby(keys, sort=False):
        if len(g)!=2 or set(g.run)!={1,2}: raise ValueError(f'Invalid runs: {key}')
        g=g.set_index('run')
        r={'model':key[0],'story_id':key[1],'story':g.loc[1,'story'],'temperature':key[2],
           'warnings_run1':g.loc[1,'warnings'],'warnings_run2':g.loc[2,'warnings'],
           'errors_run1':g.loc[1,'flags'],'errors_run2':g.loc[2,'flags'],
           'valid_pair':bool(g.loc[1,'valid'] and g.loc[2,'valid'])}
        for kind in TYPES:
            r[f'{kind}_run1']=int(g.loc[1,kind]);r[f'{kind}_run2']=int(g.loc[2,kind])
            r[f'{kind}_absdiff']=abs(r[f'{kind}_run1']-r[f'{kind}_run2'])
        r['total_absdiff']=sum(r[f'{k}_absdiff'] for k in TYPES)
        r['exact_all_four']=int(r['total_absdiff']==0)
        records.append(r)
    return pd.DataFrame(records)


def tests(pairs):
    """Use all attempted pairs as the block universe; errors are missing data."""
    data=pairs.copy()
    data.loc[~data.valid_pair,'total_absdiff']=np.nan
    models=list(data.model.unique())
    out=[]
    def compare(frame,group_col,levels,comparison,context):
        if frame.duplicated(['story_id',group_col]).any():
            raise ValueError('Duplicate matched observations: '+context)
        wide=frame.pivot(index='story_id',columns=group_col,values='total_absdiff').reindex(columns=levels)
        n_available=len(wide);wide=wide.dropna();n=len(wide);k=len(levels)
        base=dict(comparison=comparison,context=context,metric='total_absdiff',n_blocks=n,
                  n_blocks_available=n_available,n_blocks_excluded=n_available-n,k=k)
        if n<3 or k<2:
            out.append(dict(**base,test='not tested',status='insufficient_complete_blocks'))
            return
        arrays=[wide[level].to_numpy(float) for level in levels]
        if k>=3:
            if all(np.array_equal(arrays[0],a) for a in arrays[1:]):chi,p=0.,1.
            else:
                f=stats.friedmanchisquare(*arrays);chi,p=float(f.statistic),float(f.pvalue)
            if not np.isfinite(chi) or not np.isfinite(p):
                raise RuntimeError('Unexpected nonfinite Friedman result: '+context)
            out.append(dict(**base,test='Friedman',pair='all',chi2=chi,df=k-1,p=p,
                            kendalls_W=chi/(n*(k-1)),status='ok'))
            if p>=.05:return
        from itertools import combinations
        combos=list(combinations(levels,2))
        ps=[paired_wilcoxon(wide[a].to_numpy(),wide[b].to_numpy()) for a,b in combos]
        for (a,b),raw,adjusted in zip(combos,ps,holm(ps)):
            out.append(dict(**base,test='Wilcoxon paired',pair=f'{a} vs {b}',p=raw,p_holm=adjusted,status='ok'))
    for model in models:
        compare(data[data.model==model],'temperature',list(TEMPS),'temperature',model)
    for temp in TEMPS:
        compare(data[data.temperature==temp],'model',models,'cross_model',temp)
    wide=data.pivot(index=['story_id','model'],columns='temperature',values='total_absdiff').reindex(columns=TEMPS)
    pooled=wide.mean(axis=1).where(wide.notna().all(axis=1)).rename('total_absdiff').reset_index()
    compare(pooled,'model',models,'cross_model_temperature_mean','all_temperatures')
    return pd.DataFrame(out)


METHODOLOGY = """DMC measures selected syntactic control-construct count reproducibility.
Decision = if + elseif (else if accepted as an equivalent alias).
Merge = endif (end if accepted as an alias, explicitly audited).
Fork = fork opening, not fork again. Join = end fork/endfork.
End merge is an auxiliary fork-convergence counter, not a join.
These are NOT verified semantic UML graph nodes. Loop/switch decisions are outside scope.
No inferred closure, semantic merge or repair is added. Visible source counts remain
eligible when control balance warnings exist, even if rendering would fail. This is a
source-level consistency measure, not a rendering-validity or workflow-correctness metric.
Warnings and errors are separated. Warnings never exclude a pair. Errors denote missing
input, ambiguous selected commands, lexical text/comment/header ambiguity, multiple UML
blocks, or unresolved executable preprocessing. Both runs must be countable for a pair.
Arrow text, activities, notes, comments, swimlanes, styles, aliases, and jump targets
are shielded or treated as metadata. Their wording cannot create false selected counts.
Unknown non-control lines are warnings; ambiguous selected-control text is an error.
Only literal source constructs are counted; include/macro expansion is not attempted.
Exactly one complete UML block is required; outside prose/fences are ignored with warnings.
Exported valid/countable means scan-complete, not valid PlantUML. Structural balance
warnings do not establish rendering invalidity. Source syntax validity is not certified.
Story identity uses exact text and full SHA256, independent of workbook row order across
models. Adjacent within-workbook runs must have exact same nonempty story text.
Input workbooks must contain the same story sets. Default sheet is Reordered if present,
otherwise first sheet; --sheet overrides. API run independence cannot be verified here.
Ratio Krippendorff alpha is reported separately for each construct; no pooled alpha.
Ratio disagreement = ((a-b)/(a+b))^2; 0/0 = 0. Constant pooled values make alpha undefined
(blank), even for perfect agreement; EMR/MAD remain informative. No alpha=1 is invented.
EMR_all_four = fraction of run-pairs whose entire four-count vector matches.
MAD_sum_four = mean per-pair SUM of absolute count differences (not average per category).
Run-shift tests detect systematic shifts, not reproducibility. Holm family: four construct
run-shift tests within model/temperature; undefined tests remain blank.
Friedman uses complete matched stories; Kendall W is reported. Complete ties give p=1,W=0.
Post hoc paired Wilcoxon only follows significant Friedman p<.05; exactly two groups use
direct paired Wilcoxon. Holm family: all group pairs within each context. Unexpected
nonfinite tests raise errors, not fabricated nonsignificance. Continuous test outcomes
are integer sums or temperature-averaged sums. Pooled tests require all three temperatures.
Statistical block/exclusion counts are exported, including contexts with insufficient data.
Optional verification_sample.csv is descriptive diagnostic material; no human input is
required for scoring. Its prioritized sample cannot estimate an unbiased scanner error rate.
Input/source hashes and package versions are recorded in run_metadata.json. Rerun old
DMC results after this scanner/eligibility update; no unchanged-results claim is implied.
"""


def self_test():
    def check(body,expected):
        c,_,errors,_=scan_detailed('@startuml\nstart\n'+body+'\nstop\n@enduml')
        assert tuple(c[k] for k in TYPES)==expected,(body,c)
        assert not errors,(body,errors)
    check('if (x) then (yes)\n:A;\nelse (no)\n:B;\nendif',(1,1,0,0))
    check('->yes;\n:A;\n-[#blue]-> Back to Submit;',(0,0,0,0))
    check('|#AntiqueWhite|Admin|\n:A;',(0,0,0,0))
    check('if (x) then (yes) :A; else (no) :B; endif',(1,1,0,0))
    check('if (x and\n (y)) then (yes)\n:A;\nendif',(1,1,0,0))
    check('fork\n:A;\nfork again\n:B;\nendfork',(0,0,1,1))
    check("/'\nif (ignored) then (yes)\nendif\n'/\n:A;",(0,0,0,0))
    check('note right\nif (not code)\nendif\nendnote\n:A;',(0,0,0,0))
    check(':text\nif (not code)\nendif\nlast;',(0,0,0,0))
    c,_,e,w=scan_detailed('@startuml\nstart\nif (x) then (yes)\n:A;\nstop\n@enduml')
    assert c['decision']==1 and c['merge']==0 and not e and w
    assert scan_detailed('@startuml\nstart\n:Missing terminator\n@enduml')[2]
    assert scan_detailed('@startuml\n!include x\nstart\nstop\n@enduml')[2]
    assert np.allclose(holm([.01,.02,.03]),[.03,.04,.04])
    assert alpha([0,1,2],[0,1,2])==1.
    assert np.isnan(alpha([0,0,0],[0,0,0]))
    print('Self-tests passed')


def main():
    ap=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--input',action='append',help='WORKBOOK or MODEL=WORKBOOK; repeat per model')
    ap.add_argument('--model',default='Claude')
    ap.add_argument('--sheet',default='auto')
    ap.add_argument('--output',default='dmc_results')
    ap.add_argument('--strict',action='store_true',help='Stop after diagnostics if any count-blocking error exists')
    ap.add_argument('--validation-n',type=int,default=0,help='Optional diagnostic sample size (not required for scoring)')
    ap.add_argument('--seed',type=int,default=2026)
    ap.add_argument('--self-test',action='store_true')
    args=ap.parse_args()
    if args.self_test:self_test();return
    if not args.input:ap.error('Supply --input MODEL=WORKBOOK')
    if args.validation_n<0:ap.error('--validation-n must be nonnegative')
    output=Path(args.output);output.mkdir(parents=True,exist_ok=True)
    books=[(x.split('=',1)[0],Path(x.split('=',1)[1])) if '=' in x else (args.model,Path(x)) for x in args.input]
    books=[(model.strip(),path) for model,path in books]
    if any(not m.strip() for m,_ in books) or len({m for m,_ in books})!=len(books):
        ap.error('Model labels must be nonempty and unique')
    frames=[]
    for model,path in books:
        diagrams,_=load_book(path,model,sheet=args.sheet)
        frames.append(diagrams)
    story_sets=[set(d.story) for d in frames]
    if any(x!=story_sets[0] for x in story_sets[1:]):
        raise ValueError('Model workbooks contain different exact story sets')
    diagrams=pd.concat(frames,ignore_index=True)
    pairs=make_pairs(diagrams)
    diagrams.drop(columns=['diagram']).to_csv(output/'diagram_counts.csv',index=False)
    diagrams.loc[~diagrams.valid].drop(columns=['diagram']).to_csv(output/'parser_flags.csv',index=False)
    diagrams.loc[diagrams.warnings!=''].drop(columns=['diagram']).to_csv(output/'scanner_warnings.csv',index=False)
    pairs.to_csv(output/'all_pairs_with_flags.csv',index=False)
    pairs.loc[~pairs.valid_pair].to_csv(output/'excluded_pairs.csv',index=False)
    denominators=pairs.groupby(['model','temperature']).agg(n_pairs_total=('valid_pair','size'),n_pairs_included=('valid_pair','sum')).reset_index()
    denominators['n_pairs_excluded']=denominators.n_pairs_total-denominators.n_pairs_included
    denominators.to_csv(output/'pair_inclusion_summary.csv',index=False)
    (output/'methodology_notes.txt').write_text(METHODOLOGY,encoding='utf-8')
    import scipy
    metadata=dict(algorithm='DMC_selected_source_constructs_v2',source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        input_files=[dict(model=m,path=str(p.resolve()),sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for m,p in books],
        sheets={m:sorted(diagrams.loc[diagrams.model==m,'sheet'].unique()) for m,_ in books},
        options=vars(args),versions=dict(python=platform.python_version(),numpy=np.__version__,pandas=pd.__version__,scipy=scipy.__version__),
        countability_policy='Warnings do not exclude; lexical errors do. Rendering validity is not an eligibility filter.')
    (output/'run_metadata.json').write_text(json.dumps(metadata,indent=2),encoding='utf-8')
    if args.strict and (~diagrams.valid).any():
        raise ValueError('Count-blocking errors found; diagnostics saved. See parser_flags.csv')
    summaries=denominators.merge(summarize_pairs(pairs[pairs.valid_pair]),on=['model','temperature'],how='left')
    summaries.to_csv(output/'dmc_summary.csv',index=False)
    tests(pairs).to_csv(output/'statistical_tests.csv',index=False)
    if args.validation_n:
        rng=np.random.default_rng(args.seed);pool=diagrams.copy()
        pool['priority']=(~pool.valid).astype(int)*10+(pool.warnings!='').astype(int)
        pool['jitter']=rng.random(len(pool))
        pool.sort_values(['priority','jitter'],ascending=[False,True]).head(args.validation_n).drop(columns=['priority','jitter']).to_csv(output/'verification_sample.csv',index=False)
    print(f'Diagrams: {len(diagrams)}; count-blocking errors: {(~diagrams.valid).sum()}; warning-only: {((diagrams.warnings!="")&diagrams.valid).sum()}')
    print(f'Pairs included: {pairs.valid_pair.sum()} / {len(pairs)}. Output: {output.resolve()}')
    print(summaries[['model','temperature','n_pairs_total','n_pairs_included','n_pairs_excluded','EMR_all_four','MAD_sum_four']].to_string(index=False))


if __name__=='__main__':main()
