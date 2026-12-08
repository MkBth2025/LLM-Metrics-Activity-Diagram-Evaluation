#!/usr/bin/env python3
"""Cross-metric analysis (paper Tables 13 and 14).

Merges the per-pair / per-diagram outputs of DMC v3, GED, TJS, RAC, CCov,
FR/BR and workflow soundness on (model, story_id, temperature) and reports
Spearman correlations (pair level, pooled and within source) plus
temperature effects (Friedman across the three temperatures per source,
by story). Per-diagram metrics are aggregated to the pair level:
RAC/CCov = mean of the two runs, defect flags = 1 if either run is defective.
Nothing here is tuned to match any published value.
"""
import argparse, os
import numpy as np, pandas as pd
from scipy import stats

K = ['model', 'story_id', 'temperature']
MODELS = ['GPT', 'Claude', 'DeepSeek', 'Gemini', 'Grok']


def build(res):
    j = lambda *p: os.path.join(res, *p)
    d = pd.read_csv(j('dmc_results', 'pairs.csv'))[K + ['skeleton_similarity', 'skeleton_exact', 'both_consistent']]
    d['story_id'] = d.story_id.astype(str).str[:16]
    def norm(df):
        df = df.copy(); df['story_id'] = df.story_id.astype(str).str[:16]; return df
    g = norm(pd.read_csv(j('ged_results', 'pairs.csv')))
    gc = [c for c in ['sim_struct', 'sim_full', 'cc_struct', 'cc_full', 'identical_struct', 'identical_full'] if c in g]
    t = norm(pd.read_csv(j('tjs_results', 'pairs.csv')))
    tc = [c for c in ['tjs_soft_bigram', 'cc_soft_bigram', 'tjs_strict'] if c in t]
    def agg(f, cols, how):
        x = norm(pd.read_csv(j(*f))); return x.groupby(K)[cols].agg(how).reset_index()
    r = agg(('rac_results', 'diagram_scores.csv'), ['rac'], 'mean')
    c = agg(('ccov_results', 'diagram_scores.csv'), ['ccov'], 'mean')
    fr = norm(pd.read_csv(j('frbr_results', 'diagram_reachability.csv')))
    fr['any_defect'] = fr.any_defect.astype(float)
    fr = fr.groupby(K).agg(fr_defect=('any_defect', 'max'), nodes=('n_nodes', 'mean')).reset_index()
    w = norm(pd.read_csv(j('wfn_results', 'diagram_soundness.csv')))
    w['unsound'] = w.unsound_uml.astype(float)
    w = w.groupby(K).agg(unsound=('unsound', 'max')).reset_index()
    df = d.merge(g[K + gc], on=K).merge(t[K + tc], on=K).merge(r, on=K).merge(fr, on=K).merge(w, on=K).merge(c, on=K, how='left')
    return df


def spearman_table(df, cols, labels):
    n = len(cols); R = pd.DataFrame(np.nan, index=labels, columns=labels)
    for i in range(n):
        for k in range(n):
            s = df[[cols[i], cols[k]]].dropna()
            R.iloc[i, k] = stats.spearmanr(s.iloc[:, 0], s.iloc[:, 1])[0] if len(s) > 2 and s.nunique().min() > 1 else np.nan
    return R


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--results', required=True)
    ap.add_argument('--output', required=True)
    a = ap.parse_args()
    os.makedirs(a.output, exist_ok=True)
    df = build(a.results)
    df.to_csv(os.path.join(a.output, 'merged_pairs.csv'), index=False)
    print('merged pairs:', len(df), ' ccov available:', df.ccov.notna().sum())

    cols = ['skeleton_similarity', 'sim_struct', 'sim_full', 'tjs_soft_bigram', 'tjs_strict', 'rac', 'ccov', 'fr_defect', 'unsound', 'nodes']
    labs = ['Skeleton sim.', 'GEDstruct', 'GEDfull', 'Soft TJS', 'Strict TJS', 'RAC', 'CCov', 'FR/BR defect', 'Unsound', 'Nodes']
    keep = [(c, l) for c, l in zip(cols, labs) if c in df]
    cols, labs = [c for c, _ in keep], [l for _, l in keep]
    R = spearman_table(df, cols, labs)
    R.round(3).to_csv(os.path.join(a.output, 'table13_pooled_correlations.csv'))
    print('\nPOOLED pair-level Spearman (supplementary)\n', R.round(2).to_string())

    rows = []
    for m in MODELS:
        S = spearman_table(df[df.model == m], cols, labs)
        for i, x in enumerate(labs):
            for k in range(i + 1, len(labs)):
                rows.append(dict(model=m, a=x, b=labs[k], rho=S.iloc[i, k], n=int(df[df.model == m][[cols[i], cols[k]]].dropna().shape[0])))
    w = pd.DataFrame(rows)
    w.to_csv(os.path.join(a.output, 'correlations_within_source.csv'), index=False)
    # Table 13 = mean of the five within-source Spearman coefficients (pairs: 450 per source)
    T13 = pd.DataFrame(np.nan, index=labs, columns=labs)
    mean_rho = w.groupby(['a', 'b']).rho.mean()
    for (x, y), v in mean_rho.items():
        T13.loc[x, y] = T13.loc[y, x] = v
    for x in labs: T13.loc[x, x] = 1.0
    T13.round(3).to_csv(os.path.join(a.output, 'table13_correlations.csv'))
    print('\nTABLE 13: mean within-source Spearman\n', T13.round(2).to_string())
    ws = w.groupby(['a', 'b']).rho.agg(['min', 'median', 'max']).round(3)
    ws.to_csv(os.path.join(a.output, 'table13_within_source_range.csv'))

    # skeleton identity vs structural GED identity
    out = {}
    out['skeleton_identical_n'] = int(df.skeleton_exact.sum()); out['pairs'] = len(df)
    out['skeleton_identical_pct'] = round(100 * df.skeleton_exact.mean(), 1)
    if 'identical_struct' in df:
        s = df[df.skeleton_exact == 1]
        out['of_which_struct_identical_n'] = int(s.identical_struct.sum())
        out['of_which_struct_identical_pct'] = round(100 * s.identical_struct.mean(), 1)
    pd.Series(out).to_csv(os.path.join(a.output, 'skeleton_vs_ged_overlap.csv'), header=['value'])
    print('\n', out)

    # Table 14: temperature effects
    mets = [c for c in ['skeleton_similarity', 'sim_struct', 'sim_full', 'tjs_soft_bigram', 'rac', 'ccov', 'fr_defect', 'unsound'] if c in df]
    mean_t = df.groupby('temperature')[mets].mean().round(3)
    mean_t.to_csv(os.path.join(a.output, 'table14_means_by_temperature.csv'))
    print('\nMeans by temperature\n', mean_t.to_string())
    rows = []
    for m in MODELS + ['ALL']:
        sub = df if m == 'ALL' else df[df.model == m]
        for c in mets:
            p = sub.pivot_table(index='story_id', columns='temperature', values=c).dropna()
            if len(p) < 5 or p.values.std() == 0:
                continue
            if m == 'ALL':
                p = sub.groupby(['story_id', 'temperature'])[c].mean().unstack().dropna()
            chi, pv = stats.friedmanchisquare(*[p[x] for x in p.columns])
            rows.append(dict(source=m, metric=c, n_stories=len(p), chi2=chi, p=pv, kendalls_W=chi / (len(p) * (p.shape[1] - 1)),
                             **{f'mean_T{x}': p[x].mean() for x in p.columns}))
    f = pd.DataFrame(rows)
    f['p_holm'] = np.nan
    for src, idx in f.groupby('source').groups.items():
        ps = f.loc[idx, 'p'].values; o = np.argsort(ps); m_ = len(ps)
        adj = np.maximum.accumulate((m_ - np.arange(m_)) * ps[o]); adj = np.minimum(adj, 1)
        tmp = np.empty(m_); tmp[o] = adj; f.loc[idx, 'p_holm'] = tmp
    f.to_csv(os.path.join(a.output, 'table14_temperature_friedman.csv'), index=False)
    print('\nTemperature Friedman (pooled sources, Holm within family)\n', f[f.source == 'ALL'].round(4).to_string())


if __name__ == '__main__':
    main()
