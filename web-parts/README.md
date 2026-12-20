# JavaScript共通部品

`web-parts.js` は外部依存のないブラウザー用スクリプトです。各部品は `window.WebParts` から個別に使えます。色、配置、ジョイスティックのつまみなどは組込先で指定します。

| 部品 | 関数 | 用途 |
| --- | --- | --- |
| タップ | `onTap` | 指ごとに短いタップを検出 |
| 仮想ジョイスティック | `createJoystick` | 押した指の方向と強さを取得 |
| キーボード | `createKeyboard` | 物理キーの押下状態を取得 |
| 保存・復元 | `createStore` | 初期値、JSON復元、変更後の自動保存 |
| Canvas 2D | `createCanvas` | 高DPI対応、サイズ追従、描画ループ |
| スワイプ | `onSwipe` | 上下左右の判定 |
| タブ | `createTabs` | パネル切り替え、矢印キー移動 |
| モーダル | `createModal` | ネイティブダイアログの開閉 |

## 組み込み

単一HTMLにする場合は、`<!-- web-parts -->` を呼び出し側のスクリプトより前に置きます。

```html
<canvas id="scene" style="display:block;width:100%;height:64px"></canvas>
<!-- web-parts -->
<script>
  const parts = window.WebParts;
  const { ctx } = parts.createCanvas(document.querySelector('#scene'));
  ctx.fillRect(12, 12, 24, 24);
</script>
```

```sh
embed-parts FILE.html
html-check FILE.html
```

CLIはマーカーを埋め込み用スクリプトに置き換えます。埋め込み印のあるHTMLと、既存の `web-parts.js` 本文を埋め込んだHTMLは再実行時にスキップします。手動で組み込む場合はマーカーを `<script src="./web-parts.js"></script>`、または `web-parts.js` 本文を囲んだ `<script>` に置き換えます。

`html-check` は同梱の `createStore` にある `localStorage` を `web-storage` として静的に検出します。未使用の `createStore` も検出されます（`--strict` でない限り警告だけでは終了コード `1` にはなりません）。保存機能を使う場合は、操作後に再読み込みして値が復元されることも確認してください。

単一HTMLの [demo.html](demo.html) は組み込み済みです。保存・復元を試す場合は、作業フォルダで `python3 -m http.server 8000 --bind 127.0.0.1` を起動し、`http://127.0.0.1:8000/demo.html` を同じブラウザーで開きます。

## タップ・ジョイスティック・キーボード

```html
<style>
  .game-touch { touch-action: none; user-select: none; -webkit-user-select: none; }
  #stick, #tap { display: inline-grid; place-items: center; width: 96px; height: 96px; }
</style>
<div id="stick" class="game-touch">移動</div>
<div id="tap" class="game-touch">タップ</div>
<script>
  const stopTap = parts.onTap(document.querySelector("#tap"), () => console.log("tap"));
  const joystick = parts.createJoystick(document.querySelector("#stick"), { radius: 40 });
  const keyboard = parts.createKeyboard({
    codes: ["ArrowLeft", "ArrowRight", "Space"],
    preventDefault: true
  });

  // ゲームの描画や更新処理で参照
  const { x, y } = joystick.state;
  const movingRight = keyboard.isDown("ArrowRight");
</script>
```

- 指はポインターIDで区別します。ジョイスティックは最初の指を保持し、別の指でタップ面を同時に操作できます。離すか取り消すと軸がゼロに戻ります。
- 軸は右と下を正とし、ベクトル長を1に制限します。半径 `radius` はCSS px、中心の遊び `deadZone` は0以上1未満の割合です。既定値は40と0.15です。`onChange({ x, y, pointerId })` でも変化を受け取れます。
- タップの既定値は移動12 CSS px以内、350 ms以内です。`{ distance, duration }` で変更できます。専用の入力面に取り付け、通常のボタン操作には `click` を使います。
- `stopTap()`、`joystick.destroy()`、`keyboard.destroy()` で登録を解除します。キーの既定動作の抑止は `codes` で列挙したキーだけに適用します。

## 保存・復元

```js
const save = parts.createStore("my-game:progress:v1", { score: 0 }, {
  validate: value => value && Number.isSafeInteger(value.score),
  onError: error => console.warn("保存または復元に失敗", error)
});
console.log(save.get().score);
save.update(state => ({ ...state, score: state.score + 1 }));
```

- 保存値の読み込みは生成時に行います。キーが未登録、保存内容が壊れている、バリデーションに失敗した場合は初期値で始まります。`get()` は独立したJSON値を返します。
- 更新は `set(value)`、`update(fn)`、`reset()` で行います。自動保存は既定で変更から250 ms後です。非表示化や `pagehide` 時にも保存を試みます。`{ delay: null }` で手動保存に切り替えられます。
- `flush()` は保存に失敗すると `false` を返します。現在値はメモリに残るため、再度 `flush()` を呼べます。`destroy()` は購読を解除し、未保存の変更を保存します。
- 保存データにはJSONで表現できる値を使用し、アプリごとに固有のキーを指定します。同じキーを複数タブで同時に編集すると後の書き込みが優先されます。ファイル直開きや埋め込みビューアで永続保存できるかはブラウザーの設定に依存します。

## Canvas 2D

```html
<canvas id="scene" style="display:block;width:100%;height:160px"></canvas>
<script>
  const scene = parts.createCanvas(document.querySelector("#scene"));
  scene.start(({ ctx, width, height, dt }) => {
    ctx.clearRect(0, 0, width, height);
    ctx.fillRect(12, 12, 24, 24);
  });
</script>
```

Canvasの表示幅と高さはCSSで指定します。枠や余白が必要なら外側の要素に付けます。描画座標はCSS pxです。解像度の倍率は `maxDpr` で上限を指定できます（既定3）。`dt` の単位は秒で、既定では0.05秒を上限とします。単発描画の前には `scene.resize()`、ループの解除には `scene.stop()` を呼びます。Canvasの寸法変更時は描画状態が初期化されるため、必要な色や線幅は描画時に設定します。

[Canvasから観察札を開く作例](canvas-detail.html) では、描画と当たり判定に同じ `Path2D` を使い、CanvasとHTMLボタンから同じ詳細を開きます。

## スワイプ

```js
const stopSwipe = parts.onSwipe(document.querySelector("#swipe"), ({ direction, dx, dy }) => {
  console.log(direction, dx, dy);
}, { distance: 45, duration: 600 });
```

対象要素に `touch-action: none` を指定して四方向を扱います。横スワイプ専用の領域で縦スクロールを残す場合は `touch-action: pan-y` を指定します。最も大きく移動した軸を使い、しきい値はCSS px、制限時間はmsです。解除は `stopSwipe()` です。

## タブ・モーダル

```html
<div id="views" role="tablist" aria-label="表示切替">
  <button type="button" id="tab-a" role="tab" aria-controls="pane-a">一覧</button>
  <button type="button" id="tab-b" role="tab" aria-controls="pane-b">設定</button>
</div>
<section id="pane-a" tabindex="0">一覧の内容</section>
<section id="pane-b" tabindex="0" hidden>設定の内容</section>

<button type="button" id="open">説明を開く</button>
<dialog id="help" aria-labelledby="help-title">
  <h2 id="help-title">説明</h2>
  <button type="button" data-modal-close autofocus>閉じる</button>
</dialog>
<script>
  const tabs = parts.createTabs(document.querySelector("#views"));
  const modal = parts.createModal(document.querySelector("#help"), {
    opener: document.querySelector("#open")
  });
</script>
```

タブは `tabs.select(1)` でも切り替えられます。矢印キー、Home、Endに対応し、縦並びは `aria-orientation="vertical"` で指定します。モーダルは `modal.open()` と `modal.close()` でも操作できます。両方とも `destroy()` でイベント登録を解除できます。モーダルにはiOS Safari 15.4以降が必要です。iOS Safari 13以降のPointer Eventsを入力部品で使います。

