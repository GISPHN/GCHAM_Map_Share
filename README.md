# G-CHAM Map Share

<img src="gcham_map_share/icon.png" width="96" align="right" alt="G-CHAM Map Share icon">

**QGISで開いているプロジェクトを、離れた場所のタブレットやスマホでそのまま見られるようにする QGIS プラグインです。**
アプリのインストールは不要で、タブレットは二次元コードを読み取ってブラウザで開くだけです。

G-CHAM プラグインファミリーの一つです。

- 端末ごとに、レイヤの表示・非表示、拡大・移動、地物の情報表示を自由に操作できます（ほかの端末やPCには影響しません）
- QGISの色分け・ラベル・レイヤのグループがそのまま表示されます
- QGISで変えた内容（スタイル、レイヤの追加・削除）は、数秒でタブレットにも反映されます
- 違うネットワーク（外出先、別の庁舎など）からでも見られます。Cloudflareの無料トンネルを使い、アカウント登録は不要です
- タブレット向けの大きなスイッチ、レイヤの名前検索、「表示中だけ」の絞り込み、点の大きさの切り替えがあります
- Windows / macOS / Linux 版の QGIS 3.34 以降（QGIS 4 を含む）に対応しています

## インストール

### おすすめ：QGISに配布元を登録する（更新も自動で届きます）

1. QGISのメニューで **［プラグイン］→［プラグインの管理とインストール］** を開きます
2. 左側の **［設定］** を開き、**［追加…］** を押します
3. 名前に `G-CHAM Map Share`、URLに次のアドレスを入れて **［OK］** を押します
   ```
   https://raw.githubusercontent.com/GISPHN/GCHAM_Map_Share/main/plugins.xml
   ```
4. 左側の **［全プラグイン］** で「G-CHAM Map Share」を探して、**［プラグインをインストール］** を押します

### ZIPファイルからインストールする

1. [`dist`](dist) フォルダにある `gcham_map_share-<版>.zip` をダウンロードします
2. QGISの **［プラグイン］→［プラグインの管理とインストール］→［ZIPからインストール］** で、そのZIPを選びます

## 使い方

1. QGISで共有したいプロジェクトを開きます
2. ツールバーの G-CHAM Map Share のアイコンを押すと、右側に「G-CHAM 地図共有」のパネルが出ます
3. **［共有を始める］** を押します。少し待つと二次元コードが出ます
   （初めてのときだけ、接続用の部品を自動で準備します）
4. タブレットやスマホのカメラで二次元コードを読み取ると、地図が開きます
5. 終わったら **［共有を止める］** を押します。QGISを閉じても共有は終わります

タブレットでは、右下の **［レイヤ］** から表示する内容を選び、地図をタップすると、その場所の情報が出ます。

## 安全のための仕組みと注意

- 共有のURLには、推測できない合言葉が入っています。**URLを知っている人だけ**が開けます。
- 合言葉は共有を始めるたびに変わります。パネルの **［URLを作り直す］** で、いつでも作り直せます（古いURLは使えなくなります）。
- 地図の画像はPCで作られ、Cloudflareの通信経路を通ってタブレットに届きます。プロジェクトのファイルそのものは送りません。
- **個人情報を含む地図を共有する場合は、所属のルール（外部サービスの利用、個人情報の取り扱い）に沿っているか、事前に確認してください。**
- Cloudflare の無料トンネル（Quick Tunnel）は、アカウント不要で使える試用向けのサービスです。稼働の保証はありません。
- 共有中はPCの電源を切ったりスリープにしたりしないでください。

### 接続用の部品（cloudflared）について

- PCに `cloudflared` がすでに入っていれば、それを使います（Homebrew で入れたもの、情報システム担当が導入したものなど）。
- 入っていなければ、初回だけ Cloudflare 公式の配布元（GitHub Releases）から自動で取得し、正規のものか確かめてから使います。
  - Windows：電子署名が Cloudflare, Inc. のものかを確認します
  - macOS / Linux：Cloudflare が公開している SHA256 と一致するかを確認します
- 職場のネットワークで取得が制限されている場合は、情報システム担当の方にご相談ください。
  macOS では、ターミナルで `brew install cloudflared` を実行して入れておく方法もあります。

## つながらないとき

- タブレットで「サーバーが見つかりません」と出たら、少し待ってからページを再読み込みしてください（共有を始めた直後に起こることがあります）。
- パネルの **［このPCで開いてみる］** で、インターネットにつながっていなくても見え方を確認できます。

## ライセンス

- 本プラグイン：GPL-2.0-or-later（[LICENSE](LICENSE)）
- 同梱しているライブラリ
  - [MapLibre GL JS](https://github.com/maplibre/maplibre-gl-js)：BSD-3-Clause（`gcham_map_share/web/vendor/LICENSE-maplibre-gl.txt`）
  - [qrcode-generator](https://github.com/kazuhikoarase/qrcode-generator)（Kazuhiko Arase）：MIT（`gcham_map_share/web/vendor/LICENSE-qrcode-generator.txt`）
- `cloudflared` は同梱していません。Cloudflare, Inc. の配布物で、同社のライセンスに従います。

## 作者

GISPHN (Ryo Horiike)

不具合の報告や要望は [Issues](https://github.com/GISPHN/GCHAM_Map_Share/issues) へお寄せください。

---

### English summary

G-CHAM Map Share is a QGIS plugin that shares the project currently open in QGIS with tablets and smartphones anywhere, through a free Cloudflare Quick Tunnel (no account required). Each device toggles layers, pans, zooms and identifies features independently, with QGIS styling preserved. The URL carries an unguessable token that changes on every start. Install it by adding `https://raw.githubusercontent.com/GISPHN/GCHAM_Map_Share/main/plugins.xml` as a plugin repository in QGIS, or install the ZIP from `dist/`. Works with QGIS 3.34+ (including QGIS 4) on Windows, macOS and Linux.
