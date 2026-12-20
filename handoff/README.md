# 検証記録の引き継ぎ CLI

成果物の SHA-256 と、検証した環境・手順・結果を作業ディレクトリの `handoff.json` に記録します。Python 3.10 以上の標準ライブラリだけを使います（POSIX 環境想定）。CLI のファイルを用意し、成果物のあるディレクトリから実行します。

## 使い方

```sh
python3 handoff.py snapshot game.html assets/title.png
# 対象を編集せず、記録する環境で手順を実行する
python3 handoff.py record viewer --environment 'Linux WebKit / 414×794' \
  --step '開始を押し、ゲーム画面に遷移することを確認' \
  --result pass --evidence checks/webkit.log
python3 handoff.py record mobile --environment 'mobile Safari' \
  --step '縦持ちで開始をタップし、ゲーム画面に遷移することを確認' \
  --result pending
python3 handoff.py verify
python3 handoff.py summary
```

- `snapshot FILE...` は指定したファイルをまとめて一つの版として記録します。表示や動作に必要な画像、音声、スクリプトも指定してください。
- `record NAME --environment E --step S --result pass|fail|pending [--evidence PATH]` は、対象ファイルが現在のスナップショットに一致する場合に結果を追記します。証跡を指定する場合は、先にログや画像を作成してください。実機確認は実機で手順を実行した後に結果を登録してください。
- `verify` は各ファイルの一致・変更・欠落と、検証結果を表示します。終了コードは、対象がすべて一致すれば `0`、変更または欠落があれば `1`、引数や記録ファイルに問題がある場合などは `2` です。
- `summary` は環境・手順を含む検証結果と、未確認または再確認が必要な項目を Markdown で表示します。ファイルが変わっていてもサマリーの生成に成功すれば終了コードは `0` です。

対象ファイルに変更または欠落がある場合、合格済みの項目は「再確認が必要」と表示されます。修正後は `snapshot` で新しい版を記録し、必要な検証を実行して同じ項目名で `record` します。結果は追記され、表示には項目名ごとに最新の結果を使います。以前の版の合格は、新しい版で結果を記録するまで「再確認が必要」と表示されます。現在の版のファイルがすべて一致する場合、以前の版からの残件があっても `verify` の終了コードは `0` です。

対象と証跡には、作業ディレクトリ内の通常ファイルを相対パスで指定してください。絶対パス、`..`、途中のディレクトリを含むシンボリックリンクは拒否します。証跡はパスだけを保存します。照合するのは `snapshot` で指定したファイルの内容です。

## JSON 出力

```sh
python3 handoff.py verify --json
python3 handoff.py summary --json
```

両コマンドは同じ構造の JSON を標準出力に書き出します。

| キー | 内容 |
| --- | --- |
| `snapshot` | 対象パスとハッシュの組から計算した版の SHA-256 |
| `matches` | 現在の版の全ファイルが一致していれば `true` |
| `files` | パス、判定 `match`・`changed`・`missing`、記録時と現在の SHA-256。現在の SHA-256 を取得できない変更・欠落では `actual_sha256` は `null` |
| `results` | 項目名ごとの最新の結果。 `result` が記録時の値、`status` が照合後の値（`pass`・`fail`・`pending`・`recheck`） |
| `outstanding` | `results` のうち、`status` が `pending` または `recheck` の項目 |

引数や入出力のエラーは標準エラー出力に表示されます。

## テスト

```sh
python3 -B -m unittest -v
```

## `run`（HTML 検査の一括実行）

```sh
python3 handoff.py run game.html [依存ファイル...] [--json]
```

同梱の `../html-check/html_check.py`（`--json --strict`）で対象 HTML を検査し、結果を現在の版に記録して残件を表示します。別のチェッカーを使いたい場合は環境変数 `HANDOFF_CHECKER` にスクリプトのパスを指定してください。その場合、チェッカーは `--json --detail -- FILE.html` で起動され、`{"exit_code": 0|1|2, "checks": {...}, "detail": {...}}` 形式の JSON を標準出力に返す必要があります。記録される環境名は環境変数 `HANDOFF_CHECK_ENV` で変更できます（既定 `local / html-check`）。
