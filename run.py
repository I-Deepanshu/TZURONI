"""HKEX social-sentiment -> n+1 price prediction pipeline.

  python run.py                 # full run: Apify social + Exa news + prices
  python run.py --no-social     # skip Apify (news + price model only)
  python run.py --cached        # reuse data/raw/*.json, no API calls
"""
import argparse, json, sys, datetime as dt
from pathlib import Path
import pandas as pd
from dotenv import load_dotenv

ROOT = Path(__file__).parent
load_dotenv(ROOT / ".env")
sys.path.insert(0, str(ROOT))

import config as C
from src.ingest import fetch_prices, fetch_news
from src.model import (build_panel, walk_forward, predict_next, levels,
                       position, SENT_COLS)
from src.sentiment import label
from src import report

SOURCES = "LIHKG 財經台 + Futu/Moomoo Community"


def _load_cached(name, parse_dates=None):
    p = C.RAW / name
    if not p.exists():
        return pd.DataFrame()
    df = pd.read_json(p)
    for c in parse_dates or []:
        if c in df:
            df[c] = pd.to_datetime(df[c], utc=True, errors="coerce")
    return df


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-social", action="store_true", help="skip Apify scraping")
    ap.add_argument("--cached", action="store_true", help="reuse data/raw, no API calls")
    ap.add_argument("--news-days", type=int, default=180,
                    help="news history for TRAINING (report still shows last 10d)")
    a = ap.parse_args()

    print(f"[1/6] prices — {len(C.TICKERS)} tickers, {C.PRICE_HISTORY_DAYS}d")
    prices = fetch_prices([t["ticker"] for t in C.TICKERS])
    print(f"      {len(prices)} bars, latest {prices.date.max()}")

    print(f"[2/6] news via Exa — {a.news_days}d of history")
    if a.cached:
        news = _load_cached("news.json")
        if not news.empty:
            news["date"] = pd.to_datetime(news["date"], unit="ms",
                                          errors="coerce").dt.date
        print(f"      cached: {len(news)} articles")
    else:
        # a long window needs more results or coverage stays at ~10 articles total
        news = fetch_news(C.TICKERS, days=a.news_days,
                          num_results=min(100, max(10, a.news_days // 2)))

    print("[3/6] social via Apify")
    social = pd.DataFrame()
    if a.cached:
        social = _load_cached("social.json", ["ts_utc"])
        print(f"      cached: {len(social)} posts")
    elif a.no_social:
        print("      skipped (--no-social)")
    else:
        try:
            from src.social import scrape_all
            social = scrape_all(C.TICKERS)
        except Exception as e:
            print(f"      ! social scraping failed, continuing without it: {e}")

    print("[4/6] features + walk-forward validation")
    panel = build_panel(prices, social, news)
    oos, metrics = walk_forward(panel)
    print(f"      panel {panel.shape} | OOS {len(oos)} rows")
    if metrics:
        print("      " + " | ".join(
            f"{k}={v:.4f}" if isinstance(v, float) else f"{k}={v}"
            for k, v in metrics.items()))

    print("[5/6] n+1 prediction")
    preds = predict_next(panel)
    lv = levels(prices)

    # rank by social mentions, then |sentiment| — the brief's sort order
    cutoff = dt.date.today() - dt.timedelta(days=C.LOOKBACK_DAYS)
    recent = panel[panel["date"] >= cutoff]
    agg = recent.groupby("ticker").agg(
        mentions=("mentions", "sum"), sent=("sent_w", "mean"),
        news_sent=("news_sent", "mean")).fillna(0.0)

    rows = []
    for t in C.TICKERS:
        tk = t["ticker"]
        p = preds[preds.ticker == tk]
        if p.empty:
            continue
        p = p.iloc[0]
        mentions = float(agg["mentions"].get(tk, 0.0))
        social_s = float(agg["sent"].get(tk, 0.0))
        news_s = float(agg["news_sent"].get(tk, 0.0))
        # blend: social leads when there is chatter, news fills the gap
        blend = social_s if mentions >= 3 else (0.5 * social_s + 0.5 * news_s)
        rows.append({
            "ticker": tk, "name": t["name"],
            "current": lv[tk]["current"], "mentions": int(mentions),
            "sent": round(blend, 4), "label": label(blend),
            "news_sent": round(news_s, 4),
            "pred_ret": float(p["pred_ret"]), "pred_close": float(p["pred_close"]),
            "direction": str(p["direction"]),
            "position": position(float(p["pred_ret"]), blend, mentions),
            **{k: round(float(lv[tk][k]), 3) for k in
               ("s1", "s2", "r1", "r2", "range_low", "range_high", "pivot")},
        })
    rows.sort(key=lambda r: (-r["mentions"], -abs(r["sent"])))

    print("[6/6] report")
    news_recent = []
    if not news.empty:
        nd = news.copy()
        nd["date"] = pd.to_datetime(nd["date"], errors="coerce").dt.date
        nd = nd[nd["date"] >= cutoff].sort_values("date", ascending=False)
        news_recent = nd.to_dict("records")

    out = report.render(rows, preds, lv, oos, metrics, news_recent, prices,
                        len(social), C.OUT / "report.html", SOURCES)
    (C.OUT / "summary.json").write_text(json.dumps(
        {"generated_utc": dt.datetime.now(dt.UTC).isoformat(),
         "exchange": C.EXCHANGE, "sources": SOURCES,
         "social_posts": int(len(social)), "news_articles": int(len(news)),
         "validation": metrics, "tickers": rows}, indent=2, default=str),
        encoding="utf-8")

    print(f"\nReport : {out}")
    print(f"Summary: {C.OUT / 'summary.json'}")
    print(f"\n{'#':<3}{'TICKER':<10}{'MENT':>6}{'SENT':>8}  {'DIR':<6}{'PRED n+1':>10}  POSITION")
    for i, r in enumerate(rows, 1):
        print(f"{i:<3}{r['ticker']:<10}{r['mentions']:>6}{r['sent']:>+8.3f}  "
              f"{r['direction']:<6}{r['pred_close']:>10.2f}  {r['position']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
