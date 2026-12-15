"""Features, out-of-sample validation and the n+1 price prediction.

Honest note on sample size: the brief asks for 10 days of social data, which for
5 tickers is ~35 ticker-days - far too few to fit on alone. So the panel is pooled
across tickers over a long price history, sentiment columns are zero-filled outside
the social window with a `has_social` flag, and validation is a strictly forward
walk (expanding window, no shuffling, no peeking). Metrics inside the social window
are reported separately, with their tiny n stated.
"""
import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline

import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from src.sentiment import label

SENT_COLS = ["mentions", "sent_mean", "sent_w", "bull_ratio", "sent_disp",
             "news_sent", "news_n", "has_social"]
PRICE_COLS = ["ret_1d", "ret_5d", "vol_10d", "rsi_14", "vol_ratio", "gap_ma20"]
FEATURES = PRICE_COLS + SENT_COLS


def _rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def _price_features(g: pd.DataFrame) -> pd.DataFrame:
    g = g.sort_values("date").copy()
    c = g["close"]
    g["ret_1d"] = c.pct_change()
    g["ret_5d"] = c.pct_change(5)
    g["vol_10d"] = g["ret_1d"].rolling(10).std()
    g["rsi_14"] = _rsi(c)
    g["vol_ratio"] = g["volume"] / g["volume"].rolling(20).mean()
    g["gap_ma20"] = c / c.rolling(20).mean() - 1
    g["target"] = c.shift(-1) / c - 1          # n+1 return; NaN on the last bar
    return g


def _daily_sentiment(social: pd.DataFrame, news: pd.DataFrame) -> pd.DataFrame:
    """Collapse posts to one row per ticker-day, weighting by engagement + author."""
    rows = []
    if social is not None and not social.empty:
        s = social.copy()
        s["date"] = pd.to_datetime(s["ts_utc"], utc=True).dt.date
        from src.sentiment import score_text
        scored = s["text"].map(score_text)
        s["sent"] = [x[0] for x in scored]
        s["hits"] = [x[1] for x in scored]
        # a post with lexicon hits, likes and a senior author counts for more
        s["w"] = (1 + np.log1p(s["likes"].clip(lower=0))
                    + np.log1p(s["author_weight"].clip(lower=0))
                    + np.minimum(s["hits"], 5) / 5.0)
        for (tk, d), g in s.groupby(["ticker", "date"]):
            eff = g[g["hits"] > 0]
            rows.append({
                "ticker": tk, "date": d,
                "mentions": len(g),
                "sent_mean": g["sent"].mean(),
                "sent_w": np.average(g["sent"], weights=g["w"]) if g["w"].sum() else 0.0,
                "bull_ratio": (eff["sent"] > 0).mean() if len(eff) else 0.5,
                "sent_disp": g["sent"].std(ddof=0) if len(g) > 1 else 0.0,
                "has_social": 1.0,
            })
    daily = pd.DataFrame(rows)

    if news is not None and not news.empty:
        n = news.groupby(["ticker", "date"]).agg(
            news_sent=("sentiment", "mean"), news_n=("sentiment", "size")).reset_index()
        daily = n if daily.empty else daily.merge(n, on=["ticker", "date"], how="outer")
    return daily


def build_panel(prices: pd.DataFrame, social: pd.DataFrame,
                news: pd.DataFrame) -> pd.DataFrame:
    px = (prices.groupby("ticker", group_keys=False)[prices.columns.tolist()]
          .apply(_price_features).reset_index(drop=True))
    daily = _daily_sentiment(social, news)
    if not daily.empty:
        px = px.merge(daily, on=["ticker", "date"], how="left")
    for c in SENT_COLS:
        if c not in px:
            px[c] = 0.0
    px[SENT_COLS] = px[SENT_COLS].fillna(0.0)
    px["bull_ratio"] = px["bull_ratio"].replace(0.0, 0.5).where(px["has_social"] > 0, 0.5)
    return px.dropna(subset=PRICE_COLS).reset_index(drop=True)


def walk_forward(panel: pd.DataFrame, n_folds: int = 6, min_train: int = 120):
    """Expanding-window walk-forward. Each fold trains only on strictly earlier dates."""
    fitted = panel.dropna(subset=["target"]).sort_values("date").reset_index(drop=True)
    dates = np.array(sorted(fitted["date"].unique()))
    if len(dates) < min_train + n_folds:
        return pd.DataFrame(), {}
    edges = np.linspace(min_train, len(dates) - 1, n_folds + 1).astype(int)
    preds = []
    for i in range(n_folds):
        tr_end, te_end = dates[edges[i]], dates[edges[i + 1]]
        tr = fitted[fitted["date"] < tr_end]
        te = fitted[(fitted["date"] >= tr_end) & (fitted["date"] < te_end)]
        if len(tr) < 50 or te.empty:
            continue
        m = make_pipeline(StandardScaler(), Ridge(alpha=5.0))
        m.fit(tr[FEATURES], tr["target"])
        out = te[["ticker", "date", "close", "target"]].copy()
        out["pred"] = m.predict(te[FEATURES])
        out["fold"] = i
        preds.append(out)
    if not preds:
        return pd.DataFrame(), {}
    oos = pd.concat(preds, ignore_index=True)
    return oos, _metrics(oos)


def _metrics(oos: pd.DataFrame) -> dict:
    err = oos["pred"] - oos["target"]
    naive = oos["target"]                       # baseline: always predict 0% move
    return {
        "n": int(len(oos)),
        "mae_bps": float(np.abs(err).mean() * 1e4),
        "rmse_bps": float(np.sqrt((err ** 2).mean()) * 1e4),
        "naive_mae_bps": float(np.abs(naive).mean() * 1e4),
        "dir_acc": float(((oos["pred"] > 0) == (oos["target"] > 0)).mean()),
        "hit_rate_vs_naive": float(np.abs(err).mean() < np.abs(naive).mean()),
        "ic": float(oos[["pred", "target"]].corr().iloc[0, 1]),
    }


def predict_next(panel: pd.DataFrame) -> pd.DataFrame:
    """Fit on everything with a known target, predict the n+1 return off the last bar."""
    train = panel.dropna(subset=["target"])
    last = (panel.sort_values("date").groupby("ticker").tail(1)
            .set_index("ticker", drop=False))
    m = make_pipeline(StandardScaler(), Ridge(alpha=5.0))
    m.fit(train[FEATURES], train["target"])
    out = last[["ticker", "date", "close"] + SENT_COLS].copy()
    out["pred_ret"] = m.predict(last[FEATURES])
    out["pred_close"] = out["close"] * (1 + out["pred_ret"])
    out["direction"] = np.where(out["pred_ret"] > 0.0015, "UP",
                        np.where(out["pred_ret"] < -0.0015, "DOWN", "FLAT"))
    return out.reset_index(drop=True)


def levels(prices: pd.DataFrame, lookback: int = 60) -> dict:
    """Classic floor-trader pivots plus the recent swing range."""
    out = {}
    for tk, g in prices.groupby("ticker"):
        g = g.sort_values("date").tail(lookback)
        h, l, c = g["high"].iloc[-1], g["low"].iloc[-1], g["close"].iloc[-1]
        p = (h + l + c) / 3
        out[tk] = {
            "current": round(float(c), 3),
            "pivot": round(float(p), 3),
            "r1": round(float(2 * p - l), 3), "s1": round(float(2 * p - h), 3),
            "r2": round(float(p + (h - l)), 3), "s2": round(float(p - (h - l)), 3),
            "range_high": round(float(g["high"].max()), 3),
            "range_low": round(float(g["low"].min()), 3),
        }
    return out


def position(pred_ret: float, sent: float, mentions: float) -> str:
    """Only take a side when the model and the crowd agree and there is real chatter."""
    if mentions < 3:
        return "NO POSITION (thin data)"
    agree = np.sign(pred_ret) == np.sign(sent) and abs(sent) > 0.1
    if not agree:
        return "NO POSITION (signal conflict)"
    size = "FULL" if abs(pred_ret) > 0.01 and abs(sent) > 0.3 else "HALF"
    return f"{'LONG' if pred_ret > 0 else 'SHORT'} ({size})"
