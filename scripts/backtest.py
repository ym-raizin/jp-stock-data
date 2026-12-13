"""切り口のバックテスト + ランダム選定との比較。

使い方:
  python scripts/backtest.py                 # 開発期間（2017-06〜2023-12）
  python scripts/backtest.py --holdout       # 封印期間（2024-01〜）※新しい条件を確定したあと1回だけ
  python scripts/backtest.py --all           # 全期間

売買の判定は仮想売買ルールと同じ:
  毎週の最終営業日の終値で計画 → 翌営業日から有効。安値<=買値で約定（寄りが下なら寄り）。
  10営業日で約定しなければ不成立。利確と損切りが同じ日なら損切り。寄りが損切り以下なら寄りで決済。
  約定日に安値が損切り以下なら損切り。約定日の利確はなし。最大保有20営業日で終値手仕舞い。
  厳しめ条件（ルール17）: 指値は0.1%以上突き抜けた日だけ約定、損切りはさらに0.4%滑る。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import strategy as st  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PRICES = ROOT / "data" / "prices"
MAX_WAIT, MAX_HOLD, COST = 10, 20, 0.002   # COST = 往復手数料・スリッページの想定
# 厳しめ条件（ルール17）: 安値が指値を STRICT 以上突き抜けた日だけ約定 / 損切りはさらに STOP_SLIP 滑る
STRICT, STOP_SLIP = 0.001, 0.004
DEV = ("2017-06-01", "2023-12-31")
HOLDOUT = ("2024-01-01", "2100-01-01")


def simulate(df, si, buy, tp, stop):
    o, h, l, c = (df[k].values for k in ("Open", "High", "Low", "Close"))
    n = len(df)
    fi = next((i for i in range(si, min(si + MAX_WAIT, n)) if l[i] < buy * (1 - STRICT)), None)
    if fi is None:
        return {"status": "不成立" if si + MAX_WAIT <= n else "未確定"}
    fp = min(o[fi], buy)

    def res(xi, xp, s):
        if s == "損切り":
            xp = xp * (1 - STOP_SLIP)
        return {"status": s, "fill_date": df.index[fi], "exit_date": df.index[xi], "fill": fp,
                "exit": xp, "ret": xp / fp - 1, "hold": xi - fi}
    if l[fi] <= stop:
        return res(fi, o[fi] if o[fi] <= stop else stop, "損切り")
    for i in range(fi + 1, min(fi + 1 + MAX_HOLD, n)):
        if o[i] <= stop:
            return res(i, o[i], "損切り")
        if o[i] >= tp:
            return res(i, o[i], "利確")
        if l[i] <= stop:
            return res(i, stop, "損切り")
        if h[i] >= tp:
            return res(i, tp, "利確")
        if i == fi + MAX_HOLD:
            return res(i, c[i], "手仕舞い")
    return {"status": "未確定"}


def load():
    uni = pd.read_csv(ROOT / "data" / "universe.csv", dtype={"code": str})
    px, feats = {}, {}
    for code in uni.code:
        p = PRICES / f"{code}.csv"
        if p.exists():
            df = pd.read_csv(p, parse_dates=["Date"], index_col="Date")
            px[code] = df[df.Volume > 0]
            feats[code] = st.features(px[code])
    n225 = pd.read_csv(PRICES / "N225.csv", parse_dates=["Date"], index_col="Date")
    return uni, px, feats, n225


def run(start, end, seeds=500):
    uni, px, feats, n225 = load()
    sector = dict(zip(uni.code, uni.sector33))
    reg = st.regime(n225)
    idx = n225.index
    weeks = pd.Series(idx, index=idx).groupby(idx.to_period("W-FRI")).max()
    dates = [d for d in weeks if pd.Timestamp(start) <= d <= pd.Timestamp(end)]

    trades, pools = [], {}
    for d in dates:
        rows = [(c, f.loc[d]) for c, f in feats.items() if d in f.index]
        rows = [(c, r) for c, r in rows if st.eligible(r)]
        pools[d] = rows
        for angle, code, (buy, tp, stop, rr) in st.pick(rows, sector, st.ALL_ANGLES):
            df = px[code]
            r = simulate(df, df.index.searchsorted(d, side="right"), buy, tp, stop)
            trades.append({"plan": d, "angle": angle, "code": code, "buy": buy, "tp": tp,
                           "stop": stop, "rr": rr, "regime": reg.get(d, "平常"), **r})
    t = pd.DataFrame(trades)

    # ランダム比較: 同じ週・同じ件数を、同じ注文ルール（選定条件なし）でランダムに選ぶ
    rng = np.random.default_rng(0)
    cache = {}

    def rets_for(angle, d):
        key = (angle, d)
        if key not in cache:
            out = []
            for code, r in pools[d]:
                o = st.make_order(angle, r, use_conditions=False)
                if o:
                    df = px[code]
                    res = simulate(df, df.index.searchsorted(d, side="right"), *o[:3])
                    if res["status"] != "未確定":
                        out.append(res.get("ret", np.nan))
            cache[key] = np.array(out)
        return cache[key]

    print(f"期間 {dates[0].date()} 〜 {dates[-1].date()}（{len(dates)} 週）")
    for angle in st.ALL_ANGLES:
        a = t[(t.angle == angle) & (t.status != "未確定")]
        f = a[a.ret.notna()]
        if f.empty:
            print(f"{angle}: 約定なし"); continue
        need = a.groupby("plan").size()
        evs = []
        for _ in range(seeds):
            parts = [rng.choice(arr, size=min(k, len(arr)), replace=False)
                     for d, k in need.items() if len(arr := rets_for(angle, d))]
            x = np.concatenate(parts); x = x[~np.isnan(x)]
            evs.append(x.mean() * 100)
        evs = np.array(evs)
        ev = f.ret.mean() * 100
        w, lo = f[f.ret > 0].ret, f[f.ret <= 0].ret
        print(f"\n■ {angle}  計画{len(a)} 約定{len(f)}（約定率{len(f)/len(a):.0%}）勝率{len(w)/len(f):.0%}"
              f"  期待値{ev:+.2f}%（手数料後{ev - COST*100:+.2f}%） PF{w.sum()/-lo.sum():.2f}"
              f"  平均保有{f.hold.mean():.1f}日")
        print(f"  ランダム平均{evs.mean():+.2f}%  ランダムを上回った割合 {np.mean(evs < ev):.0%}"
              f"  上位10件を除く期待値 {f.ret.sort_values().iloc[:-10].mean()*100:+.2f}%")
        print("  年別:", {y: float(round(g.ret.mean()*100, 2)) for y, g in f.groupby(f.plan.dt.year)})
        print("  相場環境別:", {k: float(round(g.ret.mean()*100, 2)) for k, g in f.groupby("regime")})
    return t


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--holdout", action="store_true")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--seeds", type=int, default=500)
    a = ap.parse_args()
    s, e = HOLDOUT if a.holdout else (DEV[0], HOLDOUT[1]) if a.all else DEV
    run(s, e, a.seeds).to_csv(ROOT / "backtest_trades.csv", index=False)
