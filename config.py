"""Central configuration. One exchange (HKEX), five assets, two social sources."""
from pathlib import Path

ROOT = Path(__file__).parent
RAW, OUT = ROOT / "data" / "raw", ROOT / "out"
for _d in (RAW, OUT):
    _d.mkdir(parents=True, exist_ok=True)

EXCHANGE = "HKEX"
LOOKBACK_DAYS = 10          # brief: "last 10 days"
PRICE_HISTORY_DAYS = 400    # enough bars for indicators + walk-forward folds

# Our own Apify actor (source in ./actor). Owning it avoids the account-wide
# "full access" grant that apify/cheerio-scraper and apify/web-scraper demand.
ACTOR_SOCIAL = "aubergine_sandbar/hkex-social-sentiment-scraper"
ACTOR_SOCIAL_ID = "VLtSD8ybSVMe1oCHW"
MAX_THREADS_PER_TICKER = 8
ACTOR_TIMEOUT_SECS = 900
# LIHKG 財經台 is dominated by US-stock threads, so most HK blue-chip signal comes
# from scanning general finance threads for ticker mentions rather than from
# dedicated per-stock threads. Scan wide; the actor throttles to avoid 429s.
LIHKG_BOARD_PAGES = 2
LIHKG_MAX_GENERAL_THREADS = 20
LIHKG_REQ_DELAY_MS = 2000

# LIHKG 財經台 (finance board) category id.
LIHKG_FINANCE_CAT = 15

TICKERS = [
    {"ticker": "0700.HK", "code": "00700", "name": "Tencent Holdings",
     "keywords": ["騰訊", "0700", "tencent"]},
    {"ticker": "9988.HK", "code": "09988", "name": "Alibaba Group",
     "keywords": ["阿里巴巴", "阿里", "9988", "alibaba"]},
    {"ticker": "0005.HK", "code": "00005", "name": "HSBC Holdings",
     "keywords": ["滙豐", "匯豐", "0005", "hsbc"]},
    {"ticker": "1810.HK", "code": "01810", "name": "Xiaomi Corporation",
     "keywords": ["小米", "1810", "xiaomi"]},
    {"ticker": "3690.HK", "code": "03690", "name": "Meituan",
     "keywords": ["美團", "3690", "meituan"]},
]

BY_TICKER = {t["ticker"]: t for t in TICKERS}
