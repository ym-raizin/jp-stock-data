"""最新の終値で候補銘柄を選び、data/picks/latest.csv と data/picks/<日付>.csv に書く。

列: date,angle,code,name,sector33,close,buy,tp,stop,rr,regime,rsi,ma25,atr
AI（週次タスク）はこの候補から、決算が近い銘柄や悪材料がある銘柄を外すだけにする。
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

import strategy as st

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
PRICES = DATA / "prices"
PICKS = DATA / "picks"


def main() -> None:
    uni = pd.read_csv(DATA / "universe.csv", dtype={"code": str})
    name = dict(zip(uni.code, uni.name))
    sector = dict(zip(uni.code, uni.sector33))
    n225 = pd.read_csv(PRICES / "N225.csv", parse_dates=["Date"], index_col="Date")
    reg = st.regime(n225)
    asof = n225.index.max()

    rows = []
    for code in uni.code:
        p = PRICES / f"{code}.csv"
        if not p.exists():
            continue
        df = pd.read_csv(p, parse_dates=["Date"], index_col="Date")
        df = df[df.Volume > 0]
        if df.empty or df.index.max() != asof:
            continue  # 当日のデータがない銘柄は対象外
        f = st.features(df)
        r = f.iloc[-1]
        if st.eligible(r):
            rows.append((code, r))

    picks = st.pick(rows, sector)
    feats = dict(rows)
    out = pd.DataFrame([{
        "date": asof.strftime("%Y-%m-%d"), "angle": a, "code": c, "name": name.get(c, ""),
        "sector33": sector.get(c, ""), "close": feats[c].close, "buy": o[0], "tp": o[1],
        "stop": o[2], "rr": round(o[3], 2), "regime": reg.get(asof, "平常"),
        "rsi": round(feats[c].rsi, 1), "ma25": round(feats[c].ma25, 1), "atr": round(feats[c].atr, 1),
    } for a, c, o in picks], columns=["date", "angle", "code", "name", "sector33", "close", "buy",
                                     "tp", "stop", "rr", "regime", "rsi", "ma25", "atr"])
    PICKS.mkdir(parents=True, exist_ok=True)
    out.to_csv(PICKS / "latest.csv", index=False)
    out.to_csv(PICKS / f"{asof:%Y-%m-%d}.csv", index=False)
    print(f"{asof.date()} 相場環境={reg.get(asof, '平常')} 候補 {len(out)} 件")
    print(out.to_string(index=False))


if __name__ == "__main__":
    main()
