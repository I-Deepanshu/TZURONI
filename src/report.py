"""Self-contained HTML report: no CDN, no JS libraries, hand-rolled SVG.

Colour roles follow the validated reference palette:
  - sentiment is a *polarity* job  -> diverging blue<->red with a grey midpoint
  - mentions is a *magnitude* job  -> one hue (categorical slot 1)
  - direction is a *status* job    -> good/critical, always with a text label
Identity is never carried by colour alone: every mark is directly labelled and a
table view repeats the full dataset.
"""
import html, datetime as dt
import numpy as np
import pandas as pd

C1, DIV_POS, DIV_NEG = "#257de0", "#257de0", "#dc3c3d"
GOOD, CRIT, WARN = "#0aac23", "#dc3c3d", "#fbb315"


def _esc(s) -> str:
    return html.escape(str(s if s is not None else ""))


def _bar_mentions(rows) -> str:
    if not rows:
        return "<p class='empty'>No social mentions collected.</p>"
    w, rh, pad, lab = 640, 30, 8, 118
    mx = max(r["mentions"] for r in rows) or 1
    h = len(rows) * rh + pad * 2
    out = [f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="Social mentions by ticker">']
    for i, r in enumerate(rows):
        y = pad + i * rh
        bw = (w - lab - 70) * r["mentions"] / mx
        out.append(
            f'<text x="{lab-8}" y="{y+19}" class="ylab" text-anchor="end">{_esc(r["ticker"])}</text>'
            f'<rect x="{lab}" y="{y+6}" width="{max(bw,2):.1f}" height="16" rx="4" fill="{C1}">'
            f'<title>{_esc(r["ticker"])} — {r["mentions"]} mentions</title></rect>'
            f'<text x="{lab+max(bw,2)+8:.1f}" y="{y+19}" class="val">{r["mentions"]}</text>')
    return "\n".join(out) + "</svg>"


def _bar_sentiment(rows) -> str:
    if not rows:
        return "<p class='empty'>No sentiment scores.</p>"
    w, rh, pad, lab = 640, 30, 8, 118
    h = len(rows) * rh + pad * 2 + 18
    mid = lab + (w - lab - 40) / 2
    half = (w - lab - 60) / 2
    out = [f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="Sentiment score by ticker">',
           f'<line x1="{mid}" y1="{pad}" x2="{mid}" y2="{h-pad-18}" class="axis"/>']
    for i, r in enumerate(rows):
        y, s = pad + i * rh, float(r["sent"])
        bw = abs(s) * half
        x = mid if s >= 0 else mid - bw
        col = DIV_POS if s >= 0 else DIV_NEG
        out.append(
            f'<text x="{lab-8}" y="{y+19}" class="ylab" text-anchor="end">{_esc(r["ticker"])}</text>'
            f'<rect x="{x:.1f}" y="{y+6}" width="{max(bw,1.5):.1f}" height="16" rx="4" fill="{col}">'
            f'<title>{_esc(r["ticker"])} — sentiment {s:+.3f} ({_esc(r["label"])})</title></rect>'
            f'<text x="{(mid+bw+8) if s>=0 else (mid-bw-8):.1f}" y="{y+19}" class="val" '
            f'text-anchor="{"start" if s>=0 else "end"}">{s:+.2f}</text>')
    out.append(f'<text x="{mid}" y="{h-4}" class="axlab" text-anchor="middle">'
               f'bearish \u2190 0 \u2192 bullish</text>')
    return "\n".join(out) + "</svg>"


def _spark(dates, closes, pred_close, ticker) -> str:
    w, h, pad = 300, 92, 10
    xs = np.linspace(pad, w - pad - 52, len(closes))
    allv = list(closes) + [pred_close]
    lo, hi = min(allv), max(allv)
    rng = (hi - lo) or 1.0
    ys = [h - pad - (v - lo) / rng * (h - 2 * pad) for v in closes]
    pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, ys))
    py = h - pad - (pred_close - lo) / rng * (h - 2 * pad)
    px = w - pad - 46          # leave room for the value label
    up = pred_close >= closes[-1]
    col = GOOD if up else CRIT
    return (f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="{_esc(ticker)} close with n+1 forecast">'
            f'<polyline points="{pts}" fill="none" stroke="{C1}" stroke-width="2" '
            f'stroke-linejoin="round"/>'
            f'<line x1="{xs[-1]:.1f}" y1="{ys[-1]:.1f}" x2="{px}" y2="{py:.1f}" '
            f'stroke="{col}" stroke-width="2" stroke-dasharray="3 3"/>'
            f'<circle cx="{px}" cy="{py:.1f}" r="4.5" fill="{col}" stroke="var(--surface-1)" '
            f'stroke-width="2"><title>{_esc(ticker)} n+1 forecast {pred_close:.2f}</title></circle>'
            f'<text x="{px+7}" y="{py+4:.1f}" class="val" fill="{col}">{pred_close:.1f}</text>'
            f'</svg>')


def _scatter(oos) -> str:
    if oos is None or oos.empty:
        return "<p class='empty'>No out-of-sample predictions.</p>"
    d = oos.sample(min(400, len(oos)), random_state=0)
    w, h, pad = 760, 470, 54
    a = float(max(d["target"].abs().max(), d["pred"].abs().max())) or 0.01
    sx = lambda v: pad + (v + a) / (2 * a) * (w - 2 * pad)
    sy = lambda v: h - pad - (v + a) / (2 * a) * (h - 2 * pad)
    out = [f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="Predicted vs actual next-day return">',
           f'<line x1="{pad}" y1="{sy(0):.1f}" x2="{w-pad}" y2="{sy(0):.1f}" class="axis"/>',
           f'<line x1="{sx(0):.1f}" y1="{pad}" x2="{sx(0):.1f}" y2="{h-pad}" class="axis"/>',
           f'<line x1="{pad}" y1="{h-pad}" x2="{w-pad}" y2="{pad}" stroke="#c2c2c2" '
           f'stroke-width="1" stroke-dasharray="4 4"/>']
    for _, r in d.iterrows():
        hit = (r["pred"] > 0) == (r["target"] > 0)
        out.append(f'<circle cx="{sx(r["pred"]):.1f}" cy="{sy(r["target"]):.1f}" r="4.4" '
                   f'fill="{GOOD if hit else CRIT}" fill-opacity="0.55">'
                   f'<title>{_esc(r["ticker"])} pred {r["pred"]*100:+.2f}% / actual '
                   f'{r["target"]*100:+.2f}%</title></circle>')
    out.append(f'<text x="{w/2}" y="{h-6}" class="axlab" text-anchor="middle">predicted next-day return</text>')
    out.append(f'<text x="12" y="{h/2}" class="axlab" text-anchor="middle" '
               f'transform="rotate(-90 12 {h/2})">actual</text>')
    out.append(f'<text x="{w-pad}" y="{pad-10}" class="axlab" text-anchor="end">'
               f'dashed = perfect prediction</text>')
    return "\n".join(out) + "</svg>"


def _tile(lbl, val, sub="", col=None) -> str:
    c = f' style="color:{col}"' if col else ""
    return (f'<div class="tile"><div class="tl">{_esc(lbl)}</div>'
            f'<div class="tv"{c}>{_esc(val)}</div><div class="ts">{_esc(sub)}</div></div>')


def render(rank_rows, preds, levels_map, oos, metrics, news, prices,
           social_n, path, sources):
    gen = dt.datetime.now(dt.UTC).strftime("%Y-%m-%d %H:%M UTC")
    pr = preds.set_index("ticker")

    # ---- per-ticker cards
    cards = []
    for r in rank_rows:
        tk = r["ticker"]
        g = prices[prices.ticker == tk].sort_values("date").tail(40)
        lv = levels_map.get(tk, {})
        p = pr.loc[tk] if tk in pr.index else None
        pc = float(p["pred_close"]) if p is not None else float(g["close"].iloc[-1])
        dirn = str(p["direction"]) if p is not None else "FLAT"
        dcol = GOOD if dirn == "UP" else CRIT if dirn == "DOWN" else WARN
        arrow = "\u25b2" if dirn == "UP" else "\u25bc" if dirn == "DOWN" else "\u25ac"
        nws = [n for n in news if n["ticker"] == tk][:2]
        cards.append(f"""
<div class="card">
  <div class="chead"><div><div class="ct">{_esc(tk)}</div>
    <div class="cn">{_esc(r['name'])}</div></div>
    <div class="cp">{r['current']:.2f}<span class="cu"> HKD</span></div></div>
  {_spark(list(g['date']), list(g['close']), pc, tk)}
  <div class="krow"><span class="k">n+1 forecast</span>
    <span class="v" style="color:{dcol}">{arrow} {pc:.2f} ({r['pred_ret']*100:+.2f}%)</span></div>
  <div class="krow"><span class="k">Sentiment</span>
    <span class="v">{r['sent']:+.3f} · {_esc(r['label'])} · {r['mentions']} mentions</span></div>
  <div class="krow"><span class="k">Position</span>
    <span class="v">{_esc(r['position'])}</span></div>
  <div class="krow"><span class="k">Support</span>
    <span class="v">S1 {lv.get('s1','–')} · S2 {lv.get('s2','–')} · 60d low {lv.get('range_low','–')}</span></div>
  <div class="krow"><span class="k">Resistance</span>
    <span class="v">R1 {lv.get('r1','–')} · R2 {lv.get('r2','–')} · 60d high {lv.get('range_high','–')}</span></div>
  <div class="news">{''.join(f'<a href="{_esc(n["url"])}" target="_blank" rel="noopener">{_esc((n["title"] or "")[:86])}</a>' for n in nws) or '<span class="empty">no recent news</span>'}</div>
</div>""")

    trows = "".join(
        f"<tr><td>{i+1}</td><td>{_esc(r['ticker'])}</td><td>{_esc(r['name'])}</td>"
        f"<td class='n'>{r['current']:.2f}</td><td class='n'>{r['mentions']}</td>"
        f"<td class='n'>{r['sent']:+.3f}</td><td>{_esc(r['label'])}</td>"
        f"<td class='n'>{r['pred_ret']*100:+.2f}%</td><td class='n'>{r['pred_close']:.2f}</td>"
        f"<td>{_esc(r['direction'])}</td><td>{_esc(r['position'])}</td></tr>"
        for i, r in enumerate(rank_rows))

    m = metrics or {}
    beat = m.get("mae_bps", 9e9) < m.get("naive_mae_bps", 0)
    verdict = ("Beats the zero-return baseline" if beat else
               "Does NOT beat a zero-return baseline")
    vcol = GOOD if beat else CRIT
    tiles = "".join([
        _tile("OOS samples", m.get("n", 0), "expanding walk-forward"),
        _tile("Directional accuracy", f"{m.get('dir_acc',0)*100:.1f}%", "50% = coin flip",
              GOOD if m.get("dir_acc", 0) > 0.5 else CRIT),
        _tile("MAE", f"{m.get('mae_bps',0):.0f} bps", f"baseline {m.get('naive_mae_bps',0):.0f} bps",
              GOOD if beat else CRIT),
        _tile("Information coeff.", f"{m.get('ic',0):+.3f}", "corr(pred, actual)",
              GOOD if m.get("ic", 0) > 0 else CRIT),
    ])

    doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>HKEX Social Sentiment & n+1 Price Forecast</title>
<style>
:root{{color-scheme:light dark;--surface-1:#fff;--plane:#f9f9f9;--text-primary:#191919;
--text-secondary:#666;--grid:#e7e7e7;--axis:#c2c2c2;--border:rgba(11,11,11,.10)}}
@media (prefers-color-scheme:dark){{:root{{--surface-1:#191919;--plane:#0b0b0b;
--text-primary:#efefef;--text-secondary:#9c9c9c;--grid:#303030;--axis:#474747;
--border:rgba(255,255,255,.10)}}}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--plane);color:var(--text-primary);
font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}}
.wrap{{max-width:1120px;margin:0 auto;padding:32px 20px 64px}}
h1{{font-size:26px;margin:0 0 4px}} h2{{font-size:17px;margin:34px 0 12px}}
.sub{{color:var(--text-secondary);font-size:13px;margin-bottom:4px}}
.panel{{background:var(--surface-1);border:1px solid var(--border);border-radius:12px;
padding:18px 20px;margin-bottom:16px}}
.grid2{{display:grid;grid-template-columns:1fr 1fr;gap:16px}}
.cards{{display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:16px}}
.card{{background:var(--surface-1);border:1px solid var(--border);border-radius:12px;padding:16px}}
.chead{{display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:6px}}
.ct{{font-weight:650;font-size:16px}} .cn{{color:var(--text-secondary);font-size:12px}}
.cp{{font-size:21px;font-weight:600}} .cu{{font-size:11px;color:var(--text-secondary)}}
.krow{{display:flex;justify-content:space-between;gap:10px;padding:4px 0;font-size:12.5px;
border-top:1px solid var(--grid)}}
.k{{color:var(--text-secondary)}} .v{{text-align:right;font-variant-numeric:tabular-nums}}
.news{{margin-top:8px;display:flex;flex-direction:column;gap:3px}}
.news a{{font-size:11.5px;color:var(--text-secondary);text-decoration:none}}
.news a:hover{{color:{C1};text-decoration:underline}}
.tiles{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px}}
.tile{{background:var(--surface-1);border:1px solid var(--border);border-radius:10px;padding:13px 15px}}
.tl{{font-size:11.5px;color:var(--text-secondary);text-transform:uppercase;letter-spacing:.04em}}
.tv{{font-size:25px;font-weight:620;margin:3px 0}} .ts{{font-size:11.5px;color:var(--text-secondary)}}
table{{width:100%;border-collapse:collapse;font-size:12.5px}}
th,td{{padding:7px 9px;text-align:left;border-bottom:1px solid var(--grid)}}
th{{color:var(--text-secondary);font-weight:600;font-size:11.5px;text-transform:uppercase}}
td.n{{text-align:right;font-variant-numeric:tabular-nums}}
svg{{width:100%;height:auto;display:block}}
.ylab{{font-size:11.5px;fill:var(--text-primary)}}
.val{{font-size:11.5px;fill:var(--text-secondary);font-variant-numeric:tabular-nums}}
.axlab{{font-size:15px;fill:var(--text-secondary)}}
.scatter{{max-width:620px;margin:0 auto}}
.axis{{stroke:var(--axis);stroke-width:1}}
.empty{{color:var(--text-secondary);font-size:12.5px;font-style:italic}}
.note{{background:var(--surface-1);border-left:3px solid {WARN};border-radius:0 8px 8px 0;
padding:12px 15px;font-size:13px;margin:12px 0}}
.srcs{{font-size:12px;color:var(--text-secondary)}}
</style></head><body><div class="wrap">
<h1>HKEX — Social Sentiment & n+1 Price Forecast</h1>
<div class="sub">Generated {gen} · {social_n} social posts · {len(news)} news articles ·
sources: {_esc(sources)}</div>

<h2>Ranking by social mentions</h2>
<div class="grid2">
  <div class="panel"><div class="sub">Mentions in window</div>{_bar_mentions(rank_rows)}</div>
  <div class="panel"><div class="sub">Engagement-weighted sentiment</div>{_bar_sentiment(rank_rows)}</div>
</div>

<h2>Per-ticker detail</h2>
<div class="cards">{''.join(cards)}</div>

<h2>Out-of-sample validation</h2>
<div class="tiles">{tiles}</div>
<div class="note"><strong>Verdict: {_esc(verdict)}.</strong> Validation is an expanding
walk-forward: every fold trains only on dates strictly earlier than the dates it is
scored on, so no future information leaks in. Next-day equity returns are close to a
random walk; a model that fails to beat the zero-return baseline is the expected,
honest result rather than a bug.</div>
<div class="panel"><div class="sub">Predicted vs actual next-day return — green = correct direction</div>
<div class="scatter">{_scatter(oos)}</div></div>

<h2>Full data (table view)</h2>
<div class="panel"><table><thead><tr><th>#</th><th>Ticker</th><th>Name</th>
<th class="n">Price</th><th class="n">Mentions</th><th class="n">Sentiment</th><th>Label</th>
<th class="n">Pred ret</th><th class="n">Pred close</th><th>Direction</th><th>Position</th>
</tr></thead><tbody>{trows}</tbody></table></div>
<p class="srcs">Social: {_esc(sources)} via Apify · News: Exa · Prices: Yahoo Finance.
Research output, not investment advice.</p>
</div></body></html>"""
    path.write_text(doc, encoding="utf-8")
    return path
