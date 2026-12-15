"""Price bars (yfinance) and news sentiment (Exa). No Apify here - see social.py."""
import os, json, datetime as dt
import pandas as pd
import yfinance as yf
from exa_py import Exa

import sys
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
import config as C
from src.sentiment import score_text


def fetch_prices(tickers: list[str]) -> pd.DataFrame:
    """Daily OHLCV per ticker, tz-normalised to UTC dates so social can align to it."""
    start = (dt.date.today() - dt.timedelta(days=C.PRICE_HISTORY_DAYS)).isoformat()
    frames = []
    for t in tickers:
        df = yf.Ticker(t).history(start=start, interval="1d", auto_adjust=False)
        if df.empty:
            print(f"  ! no price data for {t}")
            continue
        df = df.reset_index()
        ts = pd.to_datetime(df["Date"], utc=True)
        df["date"] = ts.dt.date
        df["ticker"] = t
        frames.append(df[["ticker", "date", "Open", "High", "Low", "Close", "Volume"]])
    out = pd.concat(frames, ignore_index=True)
    out.columns = [c.lower() for c in out.columns]
    out = out.dropna(subset=["close"])   # today's bar is incomplete until the close
    return out.sort_values(["ticker", "date"]).reset_index(drop=True)


def fetch_news(tickers: list[dict], days: int = C.LOOKBACK_DAYS,
                num_results: int = 10) -> pd.DataFrame:
    """Recent news per ticker via Exa, scored with the same lexicon as social posts."""
    exa = Exa(os.environ["EXA_API_KEY"])
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    rows = []
    for t in tickers:
        q = f"{t['name']} ({t['ticker']}) Hong Kong stock news"
        try:
            res = exa.search_and_contents(
                q, num_results=num_results, start_published_date=since,
                type="auto", text={"max_characters": 1200},
            )
        except Exception as e:
            print(f"  ! exa failed for {t['ticker']}: {e}")
            continue
        for r in res.results:
            body = f"{r.title or ''}. {(r.text or '')[:1200]}"
            s, hits = score_text(body)
            pub = (r.published_date or "")[:10]
            rows.append({
                "ticker": t["ticker"], "source": "exa_news", "date": pub,
                "title": r.title, "url": r.url, "sentiment": s, "hits": hits,
            })
        print(f"  exa {t['ticker']}: {len(res.results)} articles")
    df = pd.DataFrame(rows)
    if not df.empty:
        df["date"] = pd.to_datetime(df["date"], errors="coerce", utc=True).dt.date
        df = df.dropna(subset=["date"])
    df.to_json(C.RAW / "news.json", orient="records", force_ascii=False, indent=1)
    return df
