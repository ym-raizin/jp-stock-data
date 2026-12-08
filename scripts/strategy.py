"""切り口のルール（バックテストと週次の銘柄選定で共通に使う）。

ここを変えたら、必ずバックテストをやり直してから週次の選定に使うこと。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

MIN_TURNOVER = 1e9      # 60日の売買代金（中央値）10億円以上
MAX_PRICE = 5000        # 株価5,000円以下（100株で50万円以内）
MIN_RR = 2.0
PER_ANGLE = 3           # 1回の選定で切り口ごとの最大件数
PER_SECTOR = 2          # 1回の選定で同じ業種は最大2件

# 有効な切り口（「高値圏の押し目」は2026-12のバックテストでランダム以下だったため停止）
ANGLES = ["上方修正後の押し目", "急落後の逆張り"]
ALL_ANGLES = ["高値圏の押し目", "上方修正後の押し目", "急落後の逆張り"]


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn)


def features(df: pd.DataFrame) -> pd.DataFrame:
    f = pd.DataFrame(index=df.index)
    c, h, l = df.Close, df.High, df.Low
    f["close"] = c
    f["ma25"] = c.rolling(25).mean()
    f["ma75"] = c.rolling(75).mean()
    f["ma25_slope"] = f.ma25 - f.ma25.shift(5)
    f["rsi"] = rsi(c)
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    f["atr"] = tr.rolling(14).mean()
    f["hi60"] = h.rolling(60).max()
    f["lo10"] = l.rolling(10).min()
    f["turnover"] = (c * df.Volume).rolling(60).median()
    f["ret5"] = c / c.shift(5) - 1
    vol20 = df.Volume.rolling(20).mean().shift(1)
    gap = df.Open / c.shift() - 1
    # 好材料（上方修正など）の代理: 出来高2倍以上で +5% 以上のギャップアップ
    f["event"] = ((gap >= 0.05) & (df.Volume >= 2 * vol20)).astype(int)
    f["event20"] = f.event.rolling(20).max()
    f["event_ret"] = c / c.shift(20) - 1
    return f


def eligible(r: pd.Series) -> bool:
    return not (np.isnan(r.ma75) or np.isnan(r.atr)) and r.turnover >= MIN_TURNOVER and r.close <= MAX_PRICE


def make_order(angle: str, r: pd.Series, use_conditions: bool = True):
    """(買値, 利確, 損切り, RR) を返す。条件外なら None。"""
    c, atr = r.close, r.atr
    if angle == "高値圏の押し目":
        if use_conditions and not (c > r.ma75 and r.ma25 > r.ma75 and r.ma25_slope > 0
                                   and c >= r.hi60 * 0.90 and r.rsi <= 55):
            return None
        buy = min(c - 0.5 * atr, max(r.ma25, r.lo10)); stop = buy - atr; tp = r.hi60
    elif angle == "上方修正後の押し目":
        if use_conditions and not (r.event20 == 1 and r.event_ret > 0.05 and r.rsi <= 60):
            return None
        buy = min(c - 0.5 * atr, max(r.ma25, r.lo10)); stop = buy - atr; tp = r.hi60
    elif angle == "急落後の逆張り":
        if use_conditions and not (r.ret5 <= -0.10 or r.rsi < 30):
            return None
        buy = c - 0.5 * atr; stop = buy - 1.5 * atr; tp = r.ma25
    else:  # 条件なし（比較用）
        buy = c - 0.5 * atr; stop = buy - atr; tp = buy + 2 * (buy - stop)
    buy, stop, tp = float(np.floor(buy)), float(np.floor(stop)), float(np.floor(tp))
    if not (stop < buy < c) or tp <= buy:
        return None
    rr = (tp - buy) / (buy - stop)
    if rr < MIN_RR:
        return None
    return buy, tp, stop, rr


def regime(n225: pd.DataFrame) -> pd.Series:
    """平常 / 下落基調（25日線の下で25日線も下向き）/ 急落直後（5営業日以内に-3%以上の日）"""
    c = n225.Close
    ma25 = c.rolling(25).mean()
    reg = pd.Series("平常", index=c.index)
    reg[(c < ma25) & (ma25 < ma25.shift(5))] = "下落基調"
    reg[(c.pct_change() <= -0.03).astype(int).rolling(5).max() == 1] = "急落直後"
    return reg


def pick(rows: list[tuple[str, pd.Series]], sector: dict[str, str], angles=ANGLES):
    """rows: [(code, その日の特徴量)] → [(angle, code, (buy,tp,stop,rr))]"""
    out = []
    for angle in angles:
        cands = []
        for code, r in rows:
            o = make_order(angle, r)
            if o:
                cands.append((o[3], code, o))
        cands.sort(key=lambda x: (-x[0], x[1]))
        per_sec: dict[str, int] = {}
        n = 0
        for _, code, o in cands:
            s = sector.get(code, "")
            if per_sec.get(s, 0) >= PER_SECTOR:
                continue
            per_sec[s] = per_sec.get(s, 0) + 1
            out.append((angle, code, o))
            n += 1
            if n >= PER_ANGLE:
                break
    return out
