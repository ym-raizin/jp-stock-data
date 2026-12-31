"""日本株の日足データを取得して data/ に CSV で保存する。

- 対象銘柄（universe.csv）: 東証プライムのうち、直近3か月の売買代金（中央値）上位 TOP_N 銘柄
  + watchlist.txt に書いた銘柄。毎月1日（または universe.csv が無いとき）に選び直す。
- 株価: 各銘柄 data/prices/<コード>.csv（Date,Open,High,Low,Close,AdjClose,Volume）
  - 初回は過去10年分、2回目以降は直近の差分だけ取得して追記する。
  - 株式分割などで過去の値が変わった銘柄は、10年分を取り直す。
- 日経平均: data/prices/N225.csv
"""

from __future__ import annotations

import io
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin

import pandas as pd
import requests
import jpholiday
import yfinance as yf

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
PRICES = DATA / "prices"
UNIVERSE = DATA / "universe.csv"
WATCHLIST = ROOT / "watchlist.txt"

TOP_N = 300
CHUNK = 50          # yfinance に一度に渡す銘柄数
SLEEP = 2           # チャンクごとの待ち時間（秒）
CHUNK_RETRIES = 3   # チャンクの半分以上が取れなかったときの取り直し回数（アクセス制限対策）
FRESH_RETRIES = 3   # 今日の株価がまだ入っていないときの取り直し回数
FRESH_WAIT = 600    # その間隔（秒）
FRESH_RATIO = 0.9   # 銘柄の何割に今日の行があれば「更新できた」とみなすか
JST = timezone(timedelta(hours=9))
JPX_PAGE_URL = "https://www.jpx.co.jp/markets/statistics-equities/misc/01.html"
JPX_FALLBACK_URLS = [
    "https://www.jpx.co.jp/markets/statistics-equities/misc/tvdivq0000001vg2-att/data_j.xlsx",
    "https://www.jpx.co.jp/markets/statistics-equities/misc/tvdivq0000001vg2-att/data_j.xls",
]
HEADERS = {"User-Agent": "Mozilla/5.0 (jp-stock-data; personal research)"}
COLS = ["Open", "High", "Low", "Close", "AdjClose", "Volume"]


def log(msg: str) -> None:
    print(msg, flush=True)


# ---------- 銘柄の選定 ----------

def load_jpx_prime() -> pd.DataFrame:
    """JPX の上場銘柄一覧からプライム（内国株式）を取り出す。"""
    urls = list(JPX_FALLBACK_URLS)
    try:
        page = requests.get(JPX_PAGE_URL, headers=HEADERS, timeout=60)
        page.raise_for_status()
        found = re.findall(r'href="([^"]*data_j\.xlsx?)"', page.text)
        urls = [urljoin(JPX_PAGE_URL, u) for u in found] + urls
    except Exception as e:  # noqa: BLE001
        log(f"  一覧ページの取得に失敗: {e}")

    last_err: Exception | None = None
    for url in urls:
        try:
            res = requests.get(url, headers=HEADERS, timeout=60)
            res.raise_for_status()
            log(f"  {url}")
            df = pd.read_excel(io.BytesIO(res.content), dtype=str)
            break
        except Exception as e:  # noqa: BLE001
            last_err = e
            log(f"  失敗 {url}: {e}")
    else:
        raise RuntimeError(f"JPX の銘柄一覧を取得できませんでした: {last_err}")
    df = df[df["市場・商品区分"] == "プライム（内国株式）"]
    out = pd.DataFrame({
        "code": df["コード"].str.strip(),
        "name": df["銘柄名"].str.strip(),
        "sector33": df["33業種区分"].str.strip(),
    })
    return out.reset_index(drop=True)


def read_watchlist() -> list[str]:
    if not WATCHLIST.exists():
        return []
    codes = []
    for line in WATCHLIST.read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if line:
            codes.append(line)
    return codes


def download(tickers: list[str], **kwargs) -> dict[str, pd.DataFrame]:
    """yfinance でまとめて取得し、{ticker: DataFrame} で返す。"""
    out: dict[str, pd.DataFrame] = {}
    for i in range(0, len(tickers), CHUNK):
        chunk = tickers[i:i + CHUNK]
        for attempt in range(CHUNK_RETRIES + 1):
            got = _download_chunk(chunk, out, **kwargs)
            if got * 2 >= len(chunk) or attempt == CHUNK_RETRIES:
                break
            wait = 30 * (attempt + 1)
            log(f"  {chunk[0]}.. は {got}/{len(chunk)} 銘柄しか取れず。{wait}秒待って取り直し")
            time.sleep(wait)
        time.sleep(SLEEP)
    return out


def _download_chunk(chunk: list[str], out: dict[str, pd.DataFrame], **kwargs) -> int:
    """1チャンク分を取得して out に入れ、取れた銘柄数を返す。"""
    try:
        raw = yf.download(
            chunk, group_by="ticker", auto_adjust=False,
            threads=True, progress=False, **kwargs,
        )
    except Exception as e:  # noqa: BLE001
        log(f"  download error ({chunk[0]}..): {e}")
        return 0
    got = 0
    for t in chunk:
        try:
            df = raw[t] if isinstance(raw.columns, pd.MultiIndex) else raw
        except KeyError:
            continue
        df = df.rename(columns={"Adj Close": "AdjClose"})
        df = df[[c for c in COLS if c in df.columns]].dropna(subset=["Close"])
        if not df.empty:
            df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
            df.index.name = "Date"
            out[t] = df
            got += 1
    return got


def select_universe() -> pd.DataFrame:
    log("銘柄の選定: JPX の一覧を取得")
    prime = load_jpx_prime()
    log(f"  プライム {len(prime)} 銘柄")
    tickers = [f"{c}.T" for c in prime["code"]]
    data = download(tickers, period="3mo")
    turnover = {}
    for t, df in data.items():
        turnover[t[:-2]] = float((df["Close"] * df["Volume"]).median())
    prime["turnover_median"] = prime["code"].map(turnover)
    prime = prime.dropna(subset=["turnover_median"])
    top = prime.sort_values("turnover_median", ascending=False).head(TOP_N)

    extra_rows = prime[prime["code"].isin(read_watchlist()) & ~prime["code"].isin(top["code"])]
    extra = extra_rows["code"].tolist()
    if extra:
        top = pd.concat([top, extra_rows])
    top = top.reset_index(drop=True)
    top["turnover_median"] = top["turnover_median"].round(0).astype("int64")
    log(f"  選定 {len(top)} 銘柄（ウォッチリスト追加 {len(extra)}）")
    return top


def need_reselect() -> bool:
    return (not UNIVERSE.exists()) or date.today().day == 1 or "--reselect" in sys.argv


# ---------- 株価の更新 ----------

def clean(df: pd.DataFrame, name: str = "") -> pd.DataFrame:
    """明らかにおかしい行をはじく（yfinance の返り値は癖があるため）。

    はじく行: 価格が欠けている / 0以下 / 安値が高値より上 / 始値・終値が高値〜安値の外（0.5%超）。
    1日で±50%を超える動きは本当の値動きのこともあるので、はじかずにログに出すだけ。
    """
    px = df[["Open", "High", "Low", "Close"]]
    bad = px.isna().any(axis=1) | (px <= 0).any(axis=1) | (df["Low"] > df["High"])
    tol_hi, tol_lo = df["High"] * 1.005, df["Low"] * 0.995
    bad |= (df["Open"] > tol_hi) | (df["Open"] < tol_lo) | (df["Close"] > tol_hi) | (df["Close"] < tol_lo)
    if bad.any():
        log(f"  {name}: おかしい行を {int(bad.sum())} 行はじいた（{', '.join(d.strftime('%Y-%m-%d') for d in df.index[bad][:3])} など）")
    df = df[~bad]
    jump = (df["Close"].pct_change().abs() > 0.5)
    if jump.any():
        log(f"  {name}: 1日で±50%超の動き {int(jump.sum())} 回（確認用。はじいていない）")
    return df


def save(path: Path, df: pd.DataFrame) -> None:
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df = clean(df, path.stem)
    df = df.round({"Open": 2, "High": 2, "Low": 2, "Close": 2, "AdjClose": 4})
    df["Volume"] = df["Volume"].fillna(0).astype("int64")
    df.to_csv(path, date_format="%Y-%m-%d")


def adjusted_changed(old: pd.DataFrame, new: pd.DataFrame) -> bool:
    """重なる日の終値が 1% 超ずれていたら分割等で過去が変わったとみなす。"""
    common = old.index.intersection(new.index)
    if len(common) == 0:
        return True
    a = old.loc[common, "Close"].astype(float)
    b = new.loc[common, "Close"].astype(float)
    return bool(((a - b).abs() / a).max() > 0.01)


def update_prices(tickers: dict[str, str]) -> None:
    """tickers: {保存名: yfinanceのティッカー}"""
    PRICES.mkdir(parents=True, exist_ok=True)
    fresh = [k for k in tickers if not (PRICES / f"{k}.csv").exists()]
    existing = [k for k in tickers if k not in fresh]

    if existing:
        log(f"差分更新 {len(existing)} 銘柄")
        recent = download([tickers[k] for k in existing], period="1mo")
        for k in existing:
            new = recent.get(tickers[k])
            if new is None:
                log(f"  {k}: 取得できず（スキップ）")
                continue
            path = PRICES / f"{k}.csv"
            old = pd.read_csv(path, index_col="Date", parse_dates=True)
            if adjusted_changed(old, new):
                log(f"  {k}: 過去の値が変わったため取り直し")
                fresh.append(k)
                continue
            save(path, pd.concat([old, new]))

    if fresh:
        log(f"10年分を取得 {len(fresh)} 銘柄")
        full = download([tickers[k] for k in fresh], period="10y")
        for k in fresh:
            df = full.get(tickers[k])
            if df is None:
                log(f"  {k}: 取得できず")
                continue
            save(PRICES / f"{k}.csv", df)


def main() -> None:
    DATA.mkdir(exist_ok=True)
    if need_reselect():
        uni = select_universe()
        uni.to_csv(UNIVERSE, index=False)
    uni = pd.read_csv(UNIVERSE, dtype={"code": str})

    tickers = {c: f"{c}.T" for c in uni["code"]}
    tickers["N225"] = "^N225"
    today = datetime.now(JST).date()
    if not is_market_day(today):
        log(f"{today} は東証の休場日なので、念のため取得だけして終わる")
        update_prices(tickers)
        log("完了")
        return

    for attempt in range(FRESH_RETRIES + 1):
        update_prices(tickers)
        n225_ok, ratio = freshness(tickers, today)
        log(f"今日（{today}）の行: 日経平均={'あり' if n225_ok else 'なし'} / 銘柄 {ratio:.0%}")
        if n225_ok and ratio >= FRESH_RATIO:
            log("完了")
            return
        if attempt < FRESH_RETRIES:
            log(f"まだ今日の株価がそろっていないので、{FRESH_WAIT // 60}分待って取り直す（{attempt + 1}/{FRESH_RETRIES}）")
            time.sleep(FRESH_WAIT)

    # 取り直してもそろわなければ、失敗としてActionsを赤にする（GitHubからメールが届く）
    log("今日の株価がそろわないまま終了。Yahooの反映遅れかアクセス制限の可能性")
    sys.exit(1)


def is_market_day(d: date) -> bool:
    """東証の営業日か（土日・祝日・年末年始 12/31〜1/3 を除く）。"""
    if d.weekday() >= 5 or jpholiday.is_holiday(d):
        return False
    return not ((d.month == 12 and d.day == 31) or (d.month == 1 and d.day <= 3))


def freshness(tickers: dict[str, str], today: date) -> tuple[bool, float]:
    """日経平均に今日の行があるかと、銘柄のうち今日の行がある割合。"""
    def last_date(name: str):
        p = PRICES / f"{name}.csv"
        if not p.exists():
            return None
        last = p.read_text(encoding="utf-8").rstrip().rsplit("\n", 1)[-1]
        return last.split(",", 1)[0]
    t = today.strftime("%Y-%m-%d")
    stocks = [k for k in tickers if k != "N225"]
    fresh = sum(1 for k in stocks if last_date(k) == t)
    return last_date("N225") == t, fresh / max(len(stocks), 1)


if __name__ == "__main__":
    main()
