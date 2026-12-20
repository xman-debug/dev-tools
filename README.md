# dev-tools

> Developer infrastructure tools: verification records, file peeking, asset embedding, and reusable web parts. AI-assisted development.

単一 HTML 制作とローカル開発の検証を助ける、小さな自作ツール集です。
Python ツールは標準ライブラリのみで動作します（Python 3.10 以降、POSIX 環境想定）。

> 本リポジトリのコードは AI の支援を受けて開発されています（AI-assisted development）。
> 動作は同梱テストで確認していますが、利用前に各自の環境で確認してください。

## ツール一覧

| ツール | 概要 | 入口 |
| --- | --- | --- |
| [peek](peek/README.md) | HTML / JSON / CSV / JS / CSS / Python / ログの概要を最大 20 行で表示する読み取り専用 CLI | `bin/peek FILE` |
| [html-check](html-check/README.md) | 単一 HTML の静的チェック（外部 URL、秘密情報らしき文字列、viewport、JS 構文など）。Node.js があればインライン JS の構文も確認 | `bin/html-check FILE.html [--json] [--strict]` |
| [handoff](handoff/README.md) | 成果物の SHA-256 と検証結果（環境・手順・合否）を `handoff.json` に記録し、変更後の再確認漏れを防ぐ | `bin/handoff snapshot\|record\|verify\|summary\|run` |
| [web-parts](web-parts/README.md) | 外部依存のないブラウザー用部品集（タップ、仮想ジョイスティック、キーボード、保存・復元、Canvas 2D、スワイプ、タブ、モーダル）。`window.WebParts` から利用 | `web-parts/web-parts.js`、[demo.html](web-parts/demo.html) |
| embed-parts | `web-parts.js` を単一 HTML に埋め込む（`<!-- web-parts -->` 等のマーカーを置換、埋め込み済みはスキップ） | `bin/embed-parts FILE.html` |
| embed-img | HTML 内の画像参照（裸のファイル名または `{{stem}}` トークン）を WebP の data URI に置換する | `bin/embed-img FILE.html IMG...` |

## セットアップ

インストールは不要です。クローンして `bin/` を PATH に通すか、パスを指定して実行してください。

```sh
git clone <this-repo> dev-tools
export PATH="$PWD/dev-tools/bin:$PATH"
peek README.md
html-check web-parts/demo.html
```

- `bin/handoff` / `bin/peek` / `bin/html-check` はリポジトリ内の Python スクリプトを呼ぶラッパーです（シンボリックリンク経由でも解決します）。
- `embed-img` だけ外部コマンドとして ImageMagick（`magick` または `convert`）が必要です。別の場所にある場合は環境変数 `MAGICK_BIN` で指定してください。
- `handoff run` は同梱の html-check で検査します。別チェッカーへの差し替えは [handoff/README.md](handoff/README.md) を参照してください。

## 使い方の例

単一 HTML を仕上げる流れ:

```sh
# 1. web-parts を埋め込む（マーカー <!-- web-parts --> を置換）
embed-parts game.html
# 2. 画像を data URI 化する（HTML 側の参照は裸のファイル名にしておく）
embed-img game.html title.png
# 3. 静的チェック
html-check game.html --strict
# 4. 版と検証結果を記録する
handoff snapshot game.html
handoff run game.html
handoff summary
```

各ツールの詳細（終了コード、JSON 形式、制限事項）は各ディレクトリの README を参照してください。

## テスト

```sh
(cd peek && python3 -B -m unittest -v)
(cd html-check && python3 -B -m unittest -v)
(cd handoff && python3 -B -m unittest -v)
```

## ライセンス

[MIT License](LICENSE) © 2026 Xs
