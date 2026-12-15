"""Finance-tuned sentiment for mixed Cantonese / Traditional-Chinese / English retail posts.

Off-the-shelf models (VADER, FinBERT) are English-only and score Cantonese trader
slang as neutral, which is most of LIHKG. So this is a weighted lexicon: Chinese is
matched by substring (the language has no spaces), English on word boundaries, with a
negation window that flips polarity. Output is bounded to [-1, 1].
"""
import re

# weight = conviction, not just polarity. 2.0 = an explicit directional call.
_ZH_POS = {
    "爆升": 2.0, "突破": 1.5, "新高": 1.5, "睇好": 1.8, "看好": 1.8, "造好": 1.5,
    "買入": 1.8, "吸貨": 1.5, "低吸": 1.5, "抄底": 1.5, "增持": 1.5, "長揸": 1.5,
    "上車": 1.2, "反彈": 1.2, "利好": 1.5, "強勢": 1.3, "發財": 1.2, "翻倍": 1.8,
    "做多": 1.8, "好倉": 1.5, "回升": 1.2, "穩陣": 1.0, "追貨": 1.2, "值博": 1.2,
    "升": 1.0, "漲": 1.0, "贏": 1.0, "賺": 1.2, "牛市": 1.5, "靚": 0.8,
}
_ZH_NEG = {
    "暴跌": 2.0, "插水": 2.0, "跌穿": 1.8, "新低": 1.5, "睇淡": 1.8, "看淡": 1.8,
    "沽貨": 1.8, "沽空": 1.8, "止蝕": 1.8, "蝕錢": 1.8, "套牢": 1.5, "減持": 1.5,
    "清倉": 1.8, "走人": 1.2, "爆煲": 2.0, "泡沫": 1.5, "利淡": 1.5, "弱勢": 1.3,
    "接火棒": 1.8, "損手": 1.5, "仆街": 1.5, "崩": 1.5, "熊市": 1.5, "做空": 1.8,
    "跌": 1.0, "瀉": 1.5, "輸": 1.0, "蝕": 1.2, "伏": 1.0, "垃圾": 1.3, "見財化水": 1.8,
}
_EN_POS = {
    "bullish": 2.0, "buy": 1.5, "long": 1.2, "breakout": 1.5, "rally": 1.5,
    "surge": 1.8, "soar": 1.8, "moon": 1.5, "undervalued": 1.5, "upgrade": 1.5,
    "beat": 1.3, "strong": 1.0, "gain": 1.0, "up": 0.8, "rise": 1.0, "accumulate": 1.3,
    "outperform": 1.8, "overweight": 1.5, "jump": 1.5, "record": 1.2,
    "profit": 1.0, "growth": 1.0, "boost": 1.3, "surpass": 1.5, "surging": 1.8,
}
_EN_NEG = {
    "bearish": 2.0, "sell": 1.5, "short": 1.2, "crash": 2.0, "plunge": 1.8,
    "dump": 1.8, "overvalued": 1.5, "downgrade": 1.5, "miss": 1.3, "weak": 1.0,
    "loss": 1.2, "down": 0.8, "fall": 1.0, "drop": 1.0, "cut": 1.0, "risk": 0.8,
    "underperform": 1.8, "underweight": 1.5, "slump": 1.8, "tumble": 1.8,
    "warn": 1.3, "lawsuit": 1.2, "probe": 1.2, "halt": 1.2, "crackdown": 1.5,
}
# Negation flips the next term found within _NEG_WINDOW characters.
_ZH_NEGATORS = ("唔", "冇", "不", "沒", "別", "咪", "未")
_EN_NEGATORS = ("not", "no", "never", "dont", "don't", "isn't", "cannot", "won't")
_NEG_WINDOW = 6

_EN_RE = re.compile(r"[a-z']+")


def _inflect(lex: dict[str, float]) -> dict[str, float]:
    """Headlines inflect verbs ("Cuts target price"); the lexicon lists stems only."""
    out = dict(lex)
    for term, w in lex.items():
        stem = term[:-1] if term.endswith("e") else term
        for form in (term + "s", term + "es", term + "d", stem + "ed",
                     stem + "ing", term + "ed"):
            out.setdefault(form, w)
    return out


_EN_POS, _EN_NEG = _inflect(_EN_POS), _inflect(_EN_NEG)


def _negated_zh(text: str, pos: int) -> bool:
    return any(n in text[max(0, pos - _NEG_WINDOW):pos] for n in _ZH_NEGATORS)


def score_text(text: str) -> tuple[float, int]:
    """Return (sentiment in [-1,1], number of lexicon hits).

    Hits are returned so callers can weight confident posts above hand-wavy ones.
    """
    if not text:
        return 0.0, 0
    low = text.lower()
    pos = neg = 0.0
    hits = 0

    for lex, sign in ((_ZH_POS, 1), (_ZH_NEG, -1)):
        for term, w in lex.items():
            start = 0
            while (i := text.find(term, start)) != -1:
                s = -sign if _negated_zh(text, i) else sign
                if s > 0:
                    pos += w
                else:
                    neg += w
                hits += 1
                start = i + len(term)

    words = _EN_RE.findall(low)
    for idx, w_ in enumerate(words):
        for lex, sign in ((_EN_POS, 1), (_EN_NEG, -1)):
            if w_ in lex:
                window = words[max(0, idx - 3):idx]
                s = -sign if any(n in window for n in _EN_NEGATORS) else sign
                if s > 0:
                    pos += lex[w_]
                else:
                    neg += lex[w_]
                hits += 1

    if hits == 0:
        return 0.0, 0
    return round((pos - neg) / (pos + neg), 4), hits


def label(score: float) -> str:
    return "Bullish" if score > 0.15 else "Bearish" if score < -0.15 else "Neutral"


if __name__ == "__main__":  # self-check
    cases = [
        ("騰訊今日爆升，突破新高，長揸", 1),      # strongly positive
        ("小米插水，止蝕走人，爆煲", -1),          # strongly negative
        ("唔睇好阿里，risk好大", -1),              # zh negation flips 睇好
        ("HSBC bullish breakout, strong buy", 1),
        ("not bullish on Meituan, looks weak", -1),  # en negation flips
        ("今日天氣幾好", 0),                        # no finance signal -> neutral-ish
    ]
    bad = 0
    for text, want in cases:
        s, h = score_text(text)
        got = 1 if s > 0.15 else -1 if s < -0.15 else 0
        ok = got == want
        bad += not ok
        print(f"{'ok ' if ok else 'FAIL'} s={s:+.3f} hits={h}  {text}")
    print("self-check:", "PASS" if not bad else f"{bad} FAILED")
    raise SystemExit(1 if bad else 0)
