# セッション引き継ぎ（2026-12-08 時点）

次の Claude Code セッションの開始時に貼り付ける引き継ぎメッセージ。仕様・方針の正は各 README であり、本ファイルは作業の再開に必要な要点と経緯をまとめたもの（内容が README と食い違う場合は README に従う）。

```text
CLAUDE.md、README.md、src/afsdk_wrapper/core/README.md、src/afsdk_wrapper/adapters/README.md、fakes/afsdk/README.md を読んでから作業を再開してください。

## 現在の状態（main は #23 まで）
- 疑似 AF SDK（fakes/afsdk）: PIServers・PIServer・PIPoint（FindPIPoints、RecordedValues、InterpolatedValue(s)、InterpolatedValuesAtTimes、Summary、Summaries）と PIPointList の一括取得（PIPagingConfiguration / PIPageType）を再現済み
- .NET の System 名前空間の疑似:
  - 例外の基底 Exception、String、Convert.ToInt32
  - System.Collections.Generic の List / Dictionary / KeyValuePair
  - .NET のコレクションを受け取る引数に Python の list などを渡すと FakeNotSupportedError
- core: データ型（PIValue、PointValues、PointSummaries、PointError など）、quality_from_status、order_results。言語非依存の JSON fixtures は tests/fixtures/core/
- adapters: load_afsdk()、PIClient（find_points、recorded_values、interpolated_values、interpolated_values_at_times、summaries、summary）、例外の変換
- CI: GitHub Actions（Python 3.12 / 3.13 で pytest、ruff check、ruff format --check、mypy src/ fakes/afsdk/）。テストは 259 件

## 決定済みの方針
- 本物の AF SDK がある Windows 環境は使えない。実機での検証は計画から外した（#19）
- pythonnet の挙動は、pythonnet リポジトリの CHANGELOG.md と doc/source/python.rst で確認できたものだけに依存する。一覧は adapters/README.md の「pythonnet の挙動の前提」（#20）
  - Python の list は渡さず、List[String]() などを明示的に作る
  - 列挙型の値の取り出しは Convert.ToInt32、フラグの合成は列挙型のコンストラクター
  - IDictionary は KeyValuePair で反復し、件数は Count で取る
  - 唯一の推論: エラーを包んだ値の判定に使う isinstance(値, System.Exception)
- 疑似 AF SDK の「未確定の事項」は、公式の文書で確定できたものから反映し、ラッパーはこれらに依存しない（#21 で 4 件を確定）
  - 残りは時間重み付け標準偏差の式、Bad 値をはさむ内挿、計算できないサマリーの Bad 値の種類など。PI Server の PE 関数の文書にも記載がなかった
- セッションの引き継ぎは CLAUDE.md の「セッションの引き継ぎ」に従う。開始時に docs/handoff.md を読み、引き継ぎを求められたら docs/handoff.md を書き換えて PR にする（#22 でファイルを追加、#23 で手順を CLAUDE.md に記載）

## 次の作業の候補（未決定。ユーザーに確認する）
1. core の Rust 移行を開始する（quality_from_status、order_results を Rust で実装し、tests/fixtures の JSON で Python 版との等価性を検証する）
2. ラッパーの機能を広げる（filterExpression、*ByCount 系、AF の要素・属性など）
3. 利用者向けの整備（使い方の文書、本番で初めて動かすときの確認手順）

## 注意点
- README を先に更新する。1 PR = 1 目的。PR はドラフトで作り、ユーザーが「マージ」と言ったらスカッシュマージする
- 強制プッシュはしない。マージ後は origin/main を作業ブランチに merge する
- 推奨案があれば質問せずに進め、判断の理由とほかの選択肢を PR 本文に書く。質問は AskUserQuestion で日本語で行う
- AF SDK の文書は docs-be.aveva.com/api/bundle/af-sdk/page/html/<ページID>.htm の JSON（topic_html）で取得できる（例: M_OSIsoft_AF_PI_PIPoint_Summaries、P_OSIsoft_AF_PI_PIServers_Item_2）
- PI Server などほかの文書は docs-be.aveva.com/api/search?q=... で検索し、/api/bundle/<bundle>/page/<id>.html で取得する（例: pi-server-f-da-smt/page/1021126 が StDev）
- pythonnet.github.io は名前解決できないため、raw.githubusercontent.com/pythonnet/pythonnet/master/ のファイルを読む
- OSIsoft.AF.PI と afsdk_fake は循環 import になるため、PI 側では afsdk_fake を関数の中で import している（afsdk_fake.net と afsdk_fake.exceptions は除く）
```
