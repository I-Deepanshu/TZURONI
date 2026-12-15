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
import os, re, datetime as dt
import pandas as pd
from apify_client import ApifyClient

import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import config as C

COLS = ["ticker", "source", "ts_utc", "text", "likes", "dislikes",
        "replies", "author", "author_weight", "url"]

_REL = re.compile(r"^(\d+)\s*([smhd])$", re.I)
_UNIT = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}


def _parse_ts(raw, now: dt.datetime) -> dt.datetime | None:
    """Moomoo stamps posts '14h' when recent and 'Dec 14 11:06' when older."""
    if not raw:
        return None
    raw = str(raw).strip()
    # moomoo also stamps "Yesterday 03:06" / "Today 11:20"
    if (m := re.match(r"^(yesterday|today)\s+(\d{1,2}):(\d{2})$", raw, re.I)):
        base = now - dt.timedelta(days=1 if m.group(1).lower() == "yesterday" else 0)
        return base.replace(hour=int(m.group(2)), minute=int(m.group(3)),
                            second=0, microsecond=0)
    if (m := _REL.match(raw)):
        return now - dt.timedelta(**{_UNIT[m.group(2).lower()]: int(m.group(1))})
    # Python 3.15 refuses %d without a year directive, so the year is supplied.
    for fmt, yearless in (("%b %d %H:%M", True), ("%b %d", True),
                          ("%b %d, %Y", False), ("%b %d %Y", False),
                          ("%Y-%m-%d %H:%M", False)):
        try:
            if yearless:
                t = dt.datetime.strptime(f"{now.year} {raw}",
                                         f"%Y {fmt}").replace(tzinfo=dt.UTC)
                if t > now + dt.timedelta(days=1):   # "Dec 14" read in January
                    t = t.replace(year=now.year - 1)
            else:
                t = dt.datetime.strptime(raw, fmt).replace(tzinfo=dt.UTC)
            return t
        except ValueError:
            continue
    return None


def scrape_all(tickers: list[dict], days: int = C.LOOKBACK_DAYS,
               sources: tuple[str, ...] = ("lihkg", "moomoo")) -> pd.DataFrame:
    client = ApifyClient(os.environ["APIFY_TOKEN"])
    run_input = {
        "tickers": [{"ticker": t["ticker"], "code": t["code"],
                     "keywords": t["keywords"][:2]} for t in tickers],
        "days": days,
        "sources": list(sources),
        "maxThreadsPerTicker": C.MAX_THREADS_PER_TICKER,
        "boardPages": C.LIHKG_BOARD_PAGES,
        "maxGeneralThreads": C.LIHKG_MAX_GENERAL_THREADS,
        "reqDelayMs": C.LIHKG_REQ_DELAY_MS,
    }
    print(f"  actor {C.ACTOR_SOCIAL} — {len(tickers)} tickers, sources={list(sources)}")
    # Puppeteer over 5 boards needs well over the 300 s default, and the actor
    # flushes each source as it finishes so a timeout still yields partial data.
    run = client.actor(C.ACTOR_SOCIAL).call(
        run_input=run_input,
        run_timeout=dt.timedelta(seconds=C.ACTOR_TIMEOUT_SECS),
        memory_mbytes=2048,
    )
    # apify-client returns a Run object in v2+, a plain dict in v1
    get = (lambda k: getattr(run, k, None)) if not isinstance(run, dict) else run.get
    print(f"  run {get('id')} status={get('status')} usd={get('usage_total_usd') or get('usageTotalUsd')}")
    ds = get("default_dataset_id") or get("defaultDatasetId")

    items = list(client.dataset(ds).iterate_items())
    df = pd.DataFrame(items)
    if df.empty:
        print("  ! actor returned no posts")
        return pd.DataFrame(columns=COLS)

    now = dt.datetime.now(dt.UTC)
    if "ts_utc" not in df:
        df["ts_utc"] = pd.NaT
    df["ts_utc"] = pd.to_datetime(df["ts_utc"], utc=True, errors="coerce")
    if "ts_raw" in df:                       # moomoo rows carry a raw stamp instead
        parsed = df["ts_raw"].map(lambda r: _parse_ts(r, now))
        df["ts_utc"] = df["ts_utc"].fillna(pd.to_datetime(parsed, utc=True))
    cutoff = now - dt.timedelta(days=days)
    df = (df[df["ts_utc"].isna() | (df["ts_utc"] >= cutoff)]
            .dropna(subset=["ts_utc", "ticker"])
            .reindex(columns=COLS)
            .drop_duplicates(subset=["source", "ticker", "text"]))
    df.to_json(C.RAW / "social.json", orient="records",
               force_ascii=False, date_format="iso", indent=1)
    print("  posts by source:\n" +
          df.groupby(["source", "ticker"]).size().to_string())
    return df
