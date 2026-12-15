# HKEX Social Sentiment → n+1 Price Prediction

A Python pipeline that scrapes Hong Kong retail-investor chatter about five HKEX
blue chips, enriches it with recent news, and predicts each asset's next-day
(**n+1**) close — validated with a strict walk-forward out-of-sample procedure.

Built for the CrowdWisdomTrading *HengSeng Sentiment Price Prediction Agent*
assessment.

---

## 1. What it does

```
          ┌──────────────── Apify (own actor) ────────────────┐
          │  LIHKG 財經台  (api_v2 JSON, plain HTTP)           │
          │  Futu/Moomoo  (per-ticker comments, Puppeteer)    │
          └───────────────────────┬───────────────────────────┘
                                  │  normalised posts
   Exa  ─── recent news ──────────┤  (ts_utc, text, engagement, author weight)
                                  │
   Yahoo Finance ── daily OHLCV ──┤
                                  ▼
                       feature panel (price + sentiment)
                                  ▼
            expanding walk-forward validation  →  n+1 forecast
                                  ▼
                   out/report.html   +   out/summary.json
```

### Covered assets (HKEX)

| Ticker | Name | LIHKG keywords |
|---|---|---|
| 0700.HK | Tencent Holdings | 騰訊, 0700 |
| 9988.HK | Alibaba Group | 阿里巴巴, 阿里 |
| 0005.HK | HSBC Holdings | 滙豐, 匯豐 |
| 1810.HK | Xiaomi Corporation | 小米, 1810 |
| 3690.HK | Meituan | 美團, 3690 |

### The two social sources (from the brief's allowed list)

| Source | Why | How |
|---|---|---|
| **LIHKG 財經台** | HK's dominant retail forum; the finance board is where local traders actually argue about tickers | `api_v2` returns JSON — plain HTTP, no browser, cheap |
| **Futu / Moomoo Community** | Leading HK retail brokerage, per-ticker discussion boards | Client-rendered SPA → Puppeteer |

Sources evaluated and rejected, with reasons, are documented in
[§7 Source selection](#7-source-selection-what-did-not-work).

---

## 2. Reproducing the pipeline

### Apify actor

Scraping runs through a **purpose-built actor** rather than Apify's generic
scrapers:

| | |
|---|---|
| **Actor ref** | `aubergine_sandbar/hkex-social-sentiment-scraper` |
| **Actor ID** | `VLtSD8ybSVMe1oCHW` |
| **Source** | [`actor/`](actor/) in this repo |
| **Deploy** | `python deploy_actor.py` (creates + builds it on your own account) |

> **Why not `apify/cheerio-scraper` / `apify/web-scraper`?**
> Both demand an account-wide *"full access to your account"* permission grant
> before they will run even once. That makes a pipeline painful to reproduce on
> a fresh reviewer account. An actor you own needs no grant, pins its own
> behaviour, and does the normalisation server-side.

### Setup

```bash
python -m venv .venv
.venv/Scripts/activate          # Windows;  source .venv/bin/activate on *nix
pip install -r requirements.txt
cp .env.example .env            # then fill in your own tokens
python deploy_actor.py          # one-off: build the actor on your account
python run.py
```

`.env`:

```ini
APIFY_TOKEN=apify_api_...
EXA_API_KEY=...
```

Tokens are **not** committed — `.env` is gitignored. They are supplied
separately by email, per the brief.

### Run modes

```bash
python run.py                  # full: Apify social + Exa news + prices
python run.py --no-social      # skip Apify (news + price model only)
python run.py --cached         # reuse data/raw/*.json, zero API calls
python run.py --news-days 365  # widen the news history used for training
```

Outputs land in `out/`:

* **`report.html`** — the visual report (self-contained, no CDN)
* **`summary.json`** — the same data, machine-readable

---

## 3. Per-ticker extraction

For every ticker the pipeline reports exactly what the brief asks for:

| Field | How it is derived |
|---|---|
| ticker, asset name, current price | config + last completed daily bar |
| **sentiment** | engagement-weighted lexicon score over the window, blended with news sentiment when social volume is thin |
| **direction** | model's n+1 return: `UP` / `DOWN` / `FLAT` (±15 bps deadband) |
| **position** | `LONG/SHORT (FULL/HALF)` only when model and crowd agree and there are ≥3 mentions; otherwise `NO POSITION` with the reason |
| **support / resistance** | floor-trader pivots (P, S1, S2, R1, R2) + the 60-day swing range |

---

## 4. Sentiment model

Off-the-shelf sentiment (VADER, FinBERT) is English-only and scores Cantonese
trader slang as neutral — which would discard most of LIHKG. So
[`src/sentiment.py`](src/sentiment.py) is a purpose-built weighted lexicon:

* **Chinese/Cantonese** matched by substring (the language has no word spaces):
  爆升, 插水, 止蝕, 接火棒, 睇好, 爆煲 …
* **English** matched on word boundaries, with automatic inflection
  (`cut` → `cuts`/`cutting`/`cut`) — analyst headlines say *"Cuts target price"*.
* **Negation windows** flip polarity in both languages
  (`唔睇好` → bearish, `not bullish` → bearish).
* Weights encode conviction, not just polarity: an explicit call (`爆升`, `bullish`)
  outweighs a drift word (`升`, `up`).

Self-check: `python src/sentiment.py`.

Post weighting in aggregation combines engagement and author standing:

```
w = 1 + log1p(likes) + log1p(author_level) + min(lexicon_hits, 5)/5
```

LIHKG exposes no follower count, so **member level** is used as the author
reputation proxy — the brief's "author follower counts" has no direct equivalent
on this platform.

---

## 5. Validation (and an honest result)

Validation is an **expanding-window walk-forward**: each fold trains only on
dates strictly earlier than the dates it scores. No shuffling, no leakage, and
the baseline is explicit — *always predict a 0% move*.

Reported every run:

| Metric | Meaning |
|---|---|
| `dir_acc` | directional accuracy (50% = coin flip) |
| `mae_bps` vs `naive_mae_bps` | the only comparison that matters |
| `ic` | correlation between predicted and actual next-day return |

**Result: the model does not beat the zero-return baseline.** Latest run:

| | |
|---|---|
| OOS samples | 645 ticker-days (expanding walk-forward) |
| Directional accuracy | 47.3% (50% = coin flip) |
| MAE | 195 bps vs **192 bps** for the zero baseline |
| Information coefficient | -0.124 |

Social volume that run: **38 posts** across both sources and
50 news articles.

This is reported rather than hidden, because it is the honest outcome:

1. Next-day equity returns are close to a random walk; beating a zero baseline
   on daily bars with public sentiment is genuinely hard.
2. **The sentiment features are structurally starved.** The brief specifies a
   10-day social window, which for 5 tickers is ~35 ticker-days against ~1,250
   rows of price history. For 97% of training rows the sentiment columns are
   zero-filled, so they contribute noise rather than signal.

A tuned number here would be curve-fitting, not evidence. What the repo
demonstrates is a correctly-wired pipeline with a validation procedure that is
*capable of detecting* an edge — and correctly reports that this one has none
at this sample size. See [§8 Honest limitations](#8-honest-limitations).

---

## 6. Layout

```
config.py            tickers, sources, constants
deploy_actor.py      creates + builds the Apify actor from actor/
run.py               orchestrator / CLI
actor/               the Apify actor (Node, Puppeteer)
  src/main.js        LIHKG + Moomoo scraping, normalisation
src/
  social.py          thin Apify client
  ingest.py          yfinance prices + Exa news
  sentiment.py       multilingual finance lexicon (+ self-check)
  model.py           features, walk-forward OOS, n+1 prediction, S/R levels
  report.py          self-contained HTML report (hand-rolled SVG)
out/                 report.html, summary.json
data/raw/            cached scrape payloads
```

---

## 7. Source selection: what did not work

Documented so the choices are auditable rather than arbitrary:

| Source | Outcome |
|---|---|
| **LIHKG** | ✅ Works, with two caveats below |
| **Futu/Moomoo** | ✅ Works, but client-rendered — needs Puppeteer. No public JSON API found |
| **AAStocks** | ❌ The user comment board is gone; `forum.aastocks.com` does not resolve |
| **ETNet** | ⚠️ Comment widgets exist on the quote page but are JS-driven with no discoverable endpoint; not ticker-specific enough |
| **Telegram** | ❌ Searched ~30 plausible HK finance handles; the live ones (`bastillepost`, `chasingalpha`) are general news, not per-ticker |

### LIHKG access notes (the two things that cost the most time)

**1. Search is the wrong access path.** `api_v2/thread/search` needs `&type=thread`
or it 404s — but even then it returns mostly *stale* threads: a search for 騰訊
returned 23 hits with **zero** active in the last 10 days. Browsing the board
directly (`api_v2/thread/category?cat_id=15`) returns 30 genuinely active 財經台
threads per page, and is what the actor now does.

**2. 財經台 is dominated by US stocks.** Of 120 active finance threads, only
**one** had a HK blue chip in its title — the board's busiest threads are
美股認真討論區, NVDA and SOXL. So dedicated per-stock threads yield very little,
and most HK ticker signal comes from scanning *general* finance threads for
keyword mentions. The actor does both.

**3. Rate limiting is aggressive, and it is IP-based.** Sustained `api_v2` reads
earn HTTP 429 on Apify's datacenter proxy *and* on the actor's direct IP, and the
limit tightens across repeated runs: an early run collected ~230 posts, later
runs on the same IP got ~15.

I tested the obvious hypothesis — that the 429s were caused by cookieless,
robotic-looking requests — by moving every LIHKG fetch *inside* the Puppeteer
page already open on `lihkg.com`, so the calls are same-origin, credentialed and
carry a real browser fingerprint. The result was **partial**:

* **Board listing: fixed.** Over plain HTTP the `thread/category` call was being
  429'd to zero threads; from inside the page it reliably returns 60+ active
  threads.
* **Per-thread reads: still limited.** `thread/{id}/page/{n}` keeps returning 429
  at roughly the old rate, so post volume is still capped.

So request *shape* explains the board failures, but the per-thread ceiling keys
on IP reputation, which no amount of browser realism fixes.

The code keeps the in-browser path (one shared browser for both sources is
tidier anyway), but the honest conclusion is that **the real fix is residential
proxies**, which the free Apify plan does not include — or simply running less
often. This is the main constraint on social volume, and the reason mention
counts in the report are lower than the board's real activity would suggest.

---

## 8. Honest limitations

* **Sample size.** The 10-day social window cannot support a trained sentiment
  model. The pipeline is built to scale to a longer window; the statistics will
  only become meaningful once it has.
* **No edge demonstrated.** See §5. Treat the n+1 numbers as pipeline output,
  not as a trading signal.
* **Lexicon, not a language model.** Fast, transparent and offline, but blind to
  sarcasm and context. A fine-tuned Cantonese financial model would be the next
  step.
* **Moomoo selectors are structural.** They target `class*="comment-item"`-style
  patterns and will need maintenance when the SPA changes.
* **Author influence is a proxy.** LIHKG member level, not follower count.
* **Not investment advice.** Research output only.
