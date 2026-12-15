"""Social ingestion via a purpose-built Apify actor.

Apify's generic scrapers (apify/cheerio-scraper, apify/web-scraper) need an
account-wide "full access" grant before they will run, which makes a pipeline
awkward to reproduce on a fresh account. So the scraping logic lives in our own
actor instead (see ../actor): no permission prompt, a pinned actor ID, and the
normalisation happens actor-side so this module stays a thin client.

Sources, both from the brief's allowed list:
  lihkg  - 財經台 finance board, via its api_v2 JSON (plain HTTP, cheap)
  moomoo - Futu/Moomoo per-ticker community comments (client-rendered -> Puppeteer)
"""
import os
import pandas as pd
from apify_client import ApifyClient

import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import config as C

COLS = ["ticker", "source", "ts_utc", "text", "likes", "dislikes",
        "replies", "author", "author_weight", "url"]


def scrape_all(tickers: list[dict], days: int = C.LOOKBACK_DAYS,
               sources: tuple[str, ...] = ("lihkg", "moomoo")) -> pd.DataFrame:
    client = ApifyClient(os.environ["APIFY_TOKEN"])
    run_input = {
        "tickers": [{"ticker": t["ticker"], "code": t["code"],
                     "keywords": t["keywords"][:2]} for t in tickers],
        "days": days,
        "sources": list(sources),
        "maxThreadsPerTicker": C.MAX_THREADS_PER_TICKER,
    }
    print(f"  actor {C.ACTOR_SOCIAL} — {len(tickers)} tickers, sources={list(sources)}")
    run = client.actor(C.ACTOR_SOCIAL).call(run_input=run_input)
    # apify-client returns a Run object in v2+, a plain dict in v1
    get = (lambda k: getattr(run, k, None)) if not isinstance(run, dict) else run.get
    print(f"  run {get('id')} status={get('status')} usd={get('usage_total_usd') or get('usageTotalUsd')}")
    ds = get("default_dataset_id") or get("defaultDatasetId")

    items = list(client.dataset(ds).iterate_items())
    df = pd.DataFrame(items)
    if df.empty:
        print("  ! actor returned no posts")
        return pd.DataFrame(columns=COLS)

    df["ts_utc"] = pd.to_datetime(df["ts_utc"], utc=True, errors="coerce")
    df = (df.dropna(subset=["ts_utc", "ticker"])
            .reindex(columns=COLS)
            .drop_duplicates(subset=["source", "ticker", "text"]))
    df.to_json(C.RAW / "social.json", orient="records",
               force_ascii=False, date_format="iso", indent=1)
    print("  posts by source:\n" +
          df.groupby(["source", "ticker"]).size().to_string())
    return df
