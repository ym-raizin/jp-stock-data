"""J-Quants（Freeプラン）で、必要なデータが取れるかを確認するだけのスクリプト。

規約上、取得したデータそのものを公開してはいけないので、
このスクリプトは「件数・日付・項目名」だけをログに出し、ファイルには何も保存しない。
（公開リポジトリの Actions のログは誰でも見られるため）

確認すること:
  1. 上場銘柄一覧: 過去の日付と最近の日付で銘柄数を比べ、消えた銘柄（上場廃止など）が何件あるか
  2. 消えた銘柄の株価（日足）が、上場していた期間について取れるか
  3. 日足に「調整前の株価」と「調整係数」の項目があるか
"""
from __future__ import annotations

import os
import sys
import time

import requests

BASE = "https://api.jquants.com/v2"
KEY = os.environ.get("JQUANTS_API_KEY", "")
WAIT = 13  # Freeプランのアクセス制限に引っかからないよう、呼び出しの間を空ける（秒）

# Freeプランは「12週間前〜2年12週間前」まで。余裕をもって内側の日付を使う
OLD_DATE = "2024-10-01"
NEW_DATE = "2026-09-01"


def get(path: str, **params) -> list[dict]:
    """ページ送り（pagination_key）をたどって data を全部返す。失敗したら状態だけ表示して終了。"""
    out: list[dict] = []
    while True:
        time.sleep(WAIT)
        r = requests.get(f"{BASE}{path}", headers={"x-api-key": KEY}, params=params, timeout=60)
        if r.status_code != 200:
            # エラー文（データではない）だけ表示する
            print(f"  {path} {params} → HTTP {r.status_code}: {r.text[:300]}")
            sys.exit(1)
        body = r.json()
        out.extend(body.get("data", []))
        pk = body.get("pagination_key")
        if not pk:
            return out
        params = {**params, "pagination_key": pk}


def main() -> None:
    if not KEY:
        print("JQUANTS_API_KEY が設定されていません（GitHub の Secrets を確認）")
        sys.exit(1)

    print(f"1. 上場銘柄一覧: {OLD_DATE} と {NEW_DATE} を比較")
    old = get("/equities/master", date=OLD_DATE)
    new = get("/equities/master", date=NEW_DATE)
    old_codes = {x["Code"] for x in old}
    new_codes = {x["Code"] for x in new}
    gone = sorted(old_codes - new_codes)
    added = new_codes - old_codes
    print(f"  {OLD_DATE}: {len(old_codes)} 銘柄 / {NEW_DATE}: {len(new_codes)} 銘柄")
    print(f"  途中で消えた銘柄: {len(gone)} 件 / 途中で増えた銘柄: {len(added)} 件")
    if old:
        print(f"  銘柄一覧の項目名: {sorted(old[0].keys())}")
    segs: dict[str, int] = {}
    old_by_code = {x["Code"]: x for x in old}
    for c in gone:
        k = old_by_code[c].get("MktNm", "?")
        segs[k] = segs.get(k, 0) + 1
    print(f"  消えた銘柄の市場区分の内訳: {segs}")

    print("2. 消えた銘柄の日足が取れるか（最大3銘柄。件数と期間だけ表示）")
    prime_gone = [c for c in gone if "プライム" in old_by_code[c].get("MktNm", "")]
    sample = (prime_gone or gone)[:3]
    fields: list[str] = []
    for i, c in enumerate(sample, 1):
        bars = get("/equities/bars/daily", code=c, **{"from": OLD_DATE, "to": NEW_DATE})
        if bars:
            fields = sorted(bars[0].keys())
            print(f"  銘柄{i}: {len(bars)} 日分 / {bars[0].get('Date')} 〜 {bars[-1].get('Date')}")
        else:
            print(f"  銘柄{i}: 0 日分（取れなかった）")

    print("3. 日足の項目名（調整前の株価・調整係数があるか）")
    print(f"  {fields}")
    print("完了")


if __name__ == "__main__":
    main()
