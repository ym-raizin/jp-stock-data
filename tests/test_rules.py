"""仮想売買の判定ルール（backtest.simulate）と株価の異常値チェック（fetch_prices.clean）のテスト。

ルールシートの判定ルールとバックテストのコードが食い違っていないかを、小さな値動きの例で確かめる。
実行: pytest -q
"""
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import backtest as bt  # noqa: E402
import fetch_prices as fp  # noqa: E402

STRICT, SLIP = bt.STRICT, bt.STOP_SLIP


def bars(rows):
    """rows: [(始値, 高値, 安値, 終値), ...] を日足の DataFrame にする。0行目が計画日。"""
    idx = pd.bdate_range("2026-01-05", periods=len(rows))
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], index=idx)


FLAT = (1000, 1005, 995, 1000)  # 何も起きない日
BUY, TP, STOP = 990, 1050, 960


def run(rows):
    df = bars(rows)
    return bt.simulate(df, 1, BUY, TP, STOP)  # 計画日の翌営業日（1行目）から有効


# ---------- 約定 ----------

def test_安値が買値に触れただけでは約定しない():
    r = run([FLAT] + [(1000, 1005, BUY, 1000)] + [FLAT] * 30)
    assert r["status"] == "不成立"


def test_安値が買値を0_1パーセント以上突き抜けたら買値で約定():
    low = BUY * (1 - STRICT) - 1
    r = run([FLAT, (1000, 1005, low, 1000)] + [FLAT] * 30)
    assert r["fill"] == BUY
    assert r["fill_date"] == bars([FLAT] * 2).index[1]


def test_寄りが買値より下なら寄りで約定():
    r = run([FLAT, (980, 1000, 975, 990)] + [FLAT] * 30)
    assert r["fill"] == 980


def test_10営業日で約定しなければ不成立():
    r = run([FLAT] * 12)
    assert r["status"] == "不成立"


def test_10営業日目の約定は有効():
    low = BUY * (1 - STRICT) - 1
    r = run([FLAT] * 10 + [(1000, 1005, low, 1000)] + [FLAT] * 30)
    assert r["status"] != "不成立"


# ---------- 約定した日 ----------

def test_約定した日に損切りにも届いたら損切り_滑りあり():
    r = run([FLAT, (1000, 1005, 950, 955)] + [FLAT] * 30)
    assert r["status"] == "損切り"
    assert r["exit"] == pytest.approx(STOP * (1 - SLIP))


def test_約定した日に利確に届いても利確にしない():
    r = run([FLAT, (980, 1060, 975, 1055)] + [FLAT] * 30)
    assert r["status"] != "利確" or r["exit_date"] != r["fill_date"]


# ---------- 保有中 ----------

def fill_day():
    return (1000, 1005, BUY * (1 - STRICT) - 1, 1000)


def test_高値が利確に届いたら利確値で決済():
    r = run([FLAT, fill_day(), (1000, 1055, 995, 1040)] + [FLAT] * 30)
    assert r["status"] == "利確" and r["exit"] == TP


def test_同じ日に利確と損切りの両方に届いたら損切り():
    r = run([FLAT, fill_day(), (1000, 1060, 950, 1000)] + [FLAT] * 30)
    assert r["status"] == "損切り"
    assert r["exit"] == pytest.approx(STOP * (1 - SLIP))


def test_寄りで損切り値を下回ったら寄りで決済_窓開け():
    r = run([FLAT, fill_day(), (940, 950, 930, 945)] + [FLAT] * 30)
    assert r["status"] == "損切り"
    assert r["exit"] == pytest.approx(940 * (1 - SLIP))


def test_寄りで利確値を上回ったら寄りで決済():
    r = run([FLAT, fill_day(), (1070, 1080, 1065, 1075)] + [FLAT] * 30)
    assert r["status"] == "利確" and r["exit"] == 1070


def test_20営業日で決着しなければ終値で手仕舞い():
    r = run([FLAT, fill_day()] + [FLAT] * 30)
    assert r["status"] == "手仕舞い"
    assert r["hold"] == bt.MAX_HOLD
    assert r["exit"] == 1000


# ---------- 異常値チェック ----------

def test_おかしい行ははじく():
    df = bars([FLAT, (1000, 990, 1010, 1000), (0, 1005, 995, 1000), (1000, 1005, 995, 1100), FLAT])
    df["AdjClose"] = df["Close"]
    df["Volume"] = 100
    out = fp.clean(df, "test")
    assert len(out) == 2  # 安値>高値、価格0、終値が高値の外 の3行が消える


def test_大きな値動きははじかない():
    df = bars([FLAT, (1600, 1610, 1590, 1600)])
    df["AdjClose"] = df["Close"]
    df["Volume"] = 100
    assert len(fp.clean(df, "test")) == 2
