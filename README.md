# jp-stock-data

日本株（東証プライム）の日足データを GitHub Actions で毎日取得し、CSV で保存するリポジトリです。
スイングトレードのバックテスト用。

- `data/universe.csv` … 対象銘柄（直近3か月の売買代金上位300＋`watchlist.txt`）。毎月1日に選び直し
- `data/prices/<コード>.csv` … 日足（Date,Open,High,Low,Close,AdjClose,Volume）。過去10年分
- `data/prices/N225.csv` … 日経平均

価格は yfinance（Yahoo Finance）から取得。株式分割は調整済み、配当は AdjClose のみに反映。
個人の検証用データです。投資助言ではありません。
