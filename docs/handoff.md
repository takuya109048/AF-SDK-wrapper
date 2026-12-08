# セッション引き継ぎ（2026-12-08 時点）

次のセッションの開始時に貼り付ける引き継ぎメッセージ。仕様・方針の正は各 README であり、本ファイルは作業の再開に必要な要点と経緯をまとめたもの（内容が README と食い違う場合は README に従う）。

```text
AGENTS.md（または CLAUDE.md）、README.md、docs/usage.md、src/afsdk_wrapper/core/README.md、crates/afsdk-core/README.md、crates/afsdk-python/README.md、src/afsdk_wrapper/adapters/README.md、fakes/afsdk/README.md を読んでから作業を再開してください。

## 現在の状態（main は #35 まで）
- 疑似 AF SDK（fakes/afsdk）:
  - PI Data Archive: PIServers・PIServer・PIPoint（FindPIPoints、CurrentValue、RecordedValue(s)、RecordedValuesByCount、InterpolatedValue(s)、InterpolatedValuesByCount、InterpolatedValuesAtTimes、Summary、Summaries）と PIPointList の一括取得
  - AF の階層: PISystems・PISystem・AFDatabases・AFDatabase・AFElements・AFElement・AFAttributes・AFAttribute（名前・相対パスによる検索、GetPath、PIPoint、GetValue。データ参照は PI Point のみ）（#32）
  - filterExpression: Performance Equation の一部（取得対象の PI Point 自身の値、数値・文字列、算術・関係・And/Or/Not、括弧）を評価。includeFilteredValues は Filtered（244）の Bad 値（#34）
  - .NET の System 名前空間の疑似（Exception、String、Convert.ToInt32、List / Dictionary / KeyValuePair）。.NET コレクションの引数に Python の list などを渡すと FakeNotSupportedError
- core（Python 公開 API + Rust 実装）:
  - データ型: PIValue、PointValue(s)、PointSummaries、PointError、ElementInfo・AttributeInfo・AttributeValue（#33）など。quality_from_status、order_results は Rust（crates/afsdk-core）に委譲
  - Rust: 純粋クレート crates/afsdk-core と PyO3 バインディング crates/afsdk-python（afsdk_wrapper._rust）
- adapters:
  - PIClient（タグ検索、現在値・記録値・内挿値・サマリー、単一タグと一括取得）。記録値・内挿値の取得に filter_expression / include_filtered を追加（#35）
  - AFClient（connect、elements、element、attributes、attribute、attribute_value。パスは AF データベースからの相対パス）（#33）
- 利用者向け: docs/usage.md（使い方ガイド。Python の例は疑似 AF SDK で実行して出力を照合する文書テスト tests/docs/test_usage_guide.py で検証）（#31）
- CI: Python 3.12 / 3.13（maturin ビルド・pytest・ruff・mypy）と Rust（cargo fmt --check・cargo clippy --all-targets -- -D warnings・cargo test）。テストは Python 407 件・Rust 15 件

## 決定済みの方針
- 本物の AF SDK がある Windows 環境は使えない。実機での検証は計画から外した（#19）
- pythonnet の挙動は、pythonnet リポジトリの CHANGELOG.md と doc/source/python.rst で確認できたものだけに依存する（adapters/README.md の「pythonnet の挙動の前提」。#33 でインデクサーを追加）
- 疑似 AF SDK の文書で確認できない挙動は暫定の独自仕様とし、fakes/afsdk/README.md の「未確定の事項」に書く。ラッパーは暫定仕様に依存しない
- 機能追加は「疑似 AF SDK（README・実装・テスト）」と「adapters の公開 API」の 2 つの PR に分ける（#32→#33、#34→#35）
- core のデータ型は Python と Rust で 1 対 1 に対応させる（純粋関数がない型も Rust に構造体を置く）
- 使い方ガイドの例は文書テストで出力まで照合する。API・例外の一覧は README へのリンクにして重複させない
- filterExpression はラッパーで解釈せず AF SDK にそのまま渡す（#35）
- AGENTS.md と CLAUDE.md は単独の本文として並存させ、片方を更新したらもう片方も同期する（#25）

## 次の作業の候補（未決定。ユーザーに確認する）
1. core に新しい計算処理（時系列の前処理・集計など）を Rust 実装 + Python 公開で追加する（どの計算を追加するかの要件が未定のため、ユーザーの指定が必要）
2. AF の属性の時系列データ（AFAttribute.Data）や複数属性の一括取得（AFAttributeList）に対応する
3. 本物の AF SDK で動かすときの注意点（暫定仕様に依存しない使い方、確認できていない挙動の一覧）を利用者向けにまとめる

## 注意点
- README を先に更新する。1 PR = 1 目的。PR はドラフトで作り、ユーザーが「マージ」と言ったらスカッシュマージする
- 強制プッシュはしない。マージ後は origin/main を作業ブランチに merge する
- AGENTS.md と CLAUDE.md は更新時に必ず両方同期させる
- 推奨案があれば質問せずに進め、判断の理由とほかの選択肢を PR 本文に書く。質問は選択肢形式で日本語で行う
- PR 作成前に Python（pytest / ruff check / ruff format --check / mypy src/ fakes/afsdk/）と Rust（cargo test / cargo clippy --all-targets -- -D warnings / cargo fmt --check）をすべて確認する（Rust を変更した場合は python -m pip install -e ".[dev]" で拡張を再ビルド）
- docs/usage.md を変えたら tests/docs/test_usage_guide.py が出力例を照合する（出力例のバックスラッシュの数に注意）
- AF SDK の文書は docs-be.aveva.com/api/bundle/af-sdk/page/html/<ページID>.htm の JSON（topic_html）で取得できる（例: M_OSIsoft_AF_Asset_AFAttribute_GetValue、path-syntax-overview）
- PI Server などほかの文書は docs-be.aveva.com/api/search?q=... で検索し、/api/bundle/<bundle>/page/<id>.html で取得する（Performance Equation は pi-server-f-da-smt の 1020013・1020216・1021114・1020222 など）
- pythonnet.github.io は名前解決できないため、raw.githubusercontent.com/pythonnet/pythonnet/master/ のファイルを読む
- 疑似 AF SDK の循環 import を避けるため、OSIsoft.AF・OSIsoft.AF.Asset・OSIsoft.AF.PI では afsdk_fake のモジュールを関数の中で import している（afsdk_fake.net と afsdk_fake.exceptions は除く）
```
