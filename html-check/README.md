# html-check

スマートフォンのブラウザーやアプリ内ビューアへ渡す前に、単一ファイルの HTML を静的に確認する CLI です。Python 3.10 以降で動作し、追加の Python パッケージは不要です。

## 使い方

```sh
python3 html_check.py FILE.html [FILE2.html ...] [--json] [--strict]
python3 -B -m unittest -v
```

通常はファイルごとに日本語で結果を表示し、末尾に合計件数を出します。エラーと警告は各指摘につき 1 行で、箇所が特定できる場合は HTML の行番号が付きます。情報レベルは通常出力の合計件数と JSON に含まれます。

対象 HTML だけを入力として読み込みます。リンク先へのアクセスや JavaScript の実行は行いません。Node.js がある場合は、一時ファイルに取り出したインライン JavaScript を `node --check` に渡します。確認後に一時ファイルを削除します。

## チェック項目

| レベル | 内容 |
| --- | --- |
| エラー | ファイルの不在、読み込み失敗、UTF-8 として不正なデータ |
| エラー | インライン JavaScript の構文エラー。HTML 上の行番号、インライン script の通し番号、Node.js の診断の要約を表示 |
| エラー | API キー形式の文字列や秘密鍵ヘッダー。先頭 4 文字だけを表示し、残りを伏せ字にする。`YOUR_`、`example`、`dummy`、`xxxx` を含む明らかなプレースホルダーは除外 |
| 警告 | `src`、`href`、`action` の HTTP(S) URL と `//` で始まる URL。CSS の `@import` と外部 `url()`。本文やコメントの URL、`data:` URI は対象外 |
| 警告 | `fetch`、`XMLHttpRequest`、`WebSocket`、`EventSource`、`navigator.sendBeacon` の使用 |
| 警告 | `localStorage`、`sessionStorage` の使用。一部のアプリ内ビューアでは「The operation is insecure.」が発生し保存できないため、保存には代替手段が必要 |
| 警告 | viewport の meta 要素がない、または `width=device-width` が指定されていない |
| 警告 | ポインターやタッチのハンドラーがあるときに `touch-action` がない。タッチのハンドラーがあるときに Pointer Events のハンドラーがない |
| 警告 | `title` 要素または `html` の `lang` 属性がない。ファイルサイズが 2 MiB（2,097,152 バイト）を超える |
| 警告 | `alert`、`confirm`、`prompt` の使用。Node.js の未検出などで構文を確認できなかった場合 |
| 情報 | `env(safe-area-inset-*)` がない。ファイルのバイト数、インライン script と style の個数、Canvas、WebGL、Web Audio の有無 |

静的なパターン照合には検出漏れや誤検出があります。動的に組み立てた URL や API 名、テンプレートリテラルの展開式などは検出できない場合があります。JavaScript の構文判定には実行環境の Node.js の文法を使うため、Safari の対応状況や実行時の動作は実機で確認してください。

## 終了コード

| コード | 条件 |
| --- | --- |
| `0` | エラーなし。`--strict` 使用時は警告もなし |
| `1` | 構文や秘密情報のエラーあり、または `--strict` 使用時に警告あり |
| `2` | 引数の誤り、対象ファイルの不在、読み込み失敗、UTF-8 デコード失敗。他の指摘より優先 |

## JSON 形式

`--json` を付けると、チェック結果を標準出力に単一の JSON オブジェクトで出力します。`files` は引数の順番で並びます。`level` は `error`、`warning`、`info` のいずれかです。`line` は 1 始まりの行番号で、特定の行がなければ `null` です。引数自体が無効な場合は、使い方を標準エラー出力に表示します。

```json
{
  "files": [
    {
      "file": "missing.html",
      "findings": [
        {
          "level": "error",
          "code": "file-missing",
          "line": null,
          "message": "ファイルが見つかりません。"
        }
      ]
    }
  ],
  "summary": {
    "files": 1,
    "errors": 1,
    "warnings": 0,
    "info": 0
  }
}
```
