# セッション引き継ぎ（2026-12-08 時点）

次のセッションの開始時に貼り付ける引き継ぎメッセージ。仕様・方針の正は各 README であり、本ファイルは作業の再開に必要な要点と経緯をまとめたもの（内容が README と食い違う場合は README に従う）。

```text
AGENTS.md（または CLAUDE.md）、README.md、src/afsdk_wrapper/core/README.md、crates/afsdk-core/README.md、crates/afsdk-python/README.md、src/afsdk_wrapper/adapters/README.md、fakes/afsdk/README.md を読んでから作業を再開してください。

## 現在の状態（main は #29 まで）
- 開発ルール: AGENTS.md と CLAUDE.md を単独ファイルとして並存させ、相互同期ルールを明記済み（#25）
- 疑似 AF SDK（fakes/afsdk）:
  - PIServers・PIServer・PIPoint（FindPIPoints、CurrentValue、RecordedValue、RecordedValues、RecordedValuesByCount、InterpolatedValue(s)、InterpolatedValuesByCount、InterpolatedValuesAtTimes、Summary、Summaries）
  - PIPointList の一括取得: 単一値系（CurrentValue / RecordedValue / InterpolatedValue → AFListResults<PIPoint, AFValue>）および複数値系（PIPagingConfiguration / PIPageType）
  - 列挙型: AFSummaryTypes / AFCalculationBasis / AFTimestampCalculation / AFBoundaryType / AFRetrievalMode / PIPageType / PIPointType / AFValueStatus
  - .NET System 名前空間の疑似（Exception、String、Convert.ToInt32、System.Collections.Generic の List / Dictionary / KeyValuePair）。.NET コレクション引数に Python の list などを渡すと FakeNotSupportedError
- core（Python 公開 API + Rust 実装）:
  - Python（src/afsdk_wrapper/core）: データ型（PIValue、PointValue、PointValues、PointSummaries、PointError、RetrievalMode など）、quality_from_status、order_results（Rust へ委譲済み）
  - Rust 純粋クレート（crates/afsdk-core）: ランタイム依存なし。全データ型・quality_from_status・order_results を実装し、tests/fixtures/core/ の共有 JSON で Python 版との等価性を検証（#26、#29）
  - PyO3 バインディング（crates/afsdk-python）: maturin（abi3-py312）で内部拡張モジュール afsdk_wrapper._rust をビルド。型スタブは src/afsdk_wrapper/_rust.pyi（#27）
- adapters: load_afsdk()、PIClient（find_points、current_value、recorded_value、recorded_values、recorded_values_by_count、interpolated_value、interpolated_values、interpolated_values_by_count、interpolated_values_at_times、summaries、summary）、例外の変換
- CI: GitHub Actions（Python 3.12 / 3.13 で maturin ビルド・pytest・ruff・mypy、Rust で cargo fmt --check・cargo clippy --all-targets -- -D warnings・cargo test）。テストは Python 306 件・Rust 14 件

## 決定済みの方針
- 本物の AF SDK がある Windows 環境は使えない。実機での検証は計画から外した（#19）
- pythonnet の挙動は、pythonnet リポジトリの CHANGELOG.md と doc/source/python.rst で確認できたものだけに依存する。一覧は adapters/README.md の「pythonnet の挙動の前提」（#20）
- 疑似 AF SDK の「未確定の事項」は公式文書で確定できたものから反映し、ラッパーは暫定仕様に依存しない（#21、#28、#29）
- AGENTS.md と CLAUDE.md は単独の本文として並存させ、片方を更新したらもう片方も同期更新する（#25）
- Rust 実装は純粋クレート（crates/afsdk-core）と薄い PyO3 バインディング（crates/afsdk-python）に分離する（#26、#27）
  - extension-module feature は pyproject.toml の [tool.maturin] でのみ有効化し、リポジトリルートでの cargo test / cargo clippy --all-targets が通るようにする
  - order_results は Rust 側でインデックス計画（order_result_indices）を返し、PIValue の FFI コピーを避けつつ重複要求時のオブジェクト同一性を維持する
- セッションの引き継ぎは AGENTS.md / CLAUDE.md の「セッションの引き継ぎ」に従う（#22、#23）

## 次の作業の候補（未決定。ユーザーに確認する）
1. 利用者向けの整備（使い方の文書、本番 Windows 環境で初めて動かすときの確認手順）
2. AF の要素・属性の階層（PISystems / AFDatabase / AFElement / AFAttribute の読み取り）を追加する
3. filterExpression（Performance Equation の基本サブセット）に対応する
4. core に新しい計算処理（時系列の前処理・集計など）を Rust 実装 + Python 公開で追加する

## 注意点
- README を先に更新する。1 PR = 1 目的。PR はドラフトで作り、ユーザーが「マージ」と言ったらスカッシュマージする
- 強制プッシュはしない。マージ後は origin/main を作業ブランチに merge する
- AGENTS.md と CLAUDE.md は更新時に必ず両方同期させる
- 推奨案があれば質問せずに進め、判断の理由とほかの選択肢を PR 本文に書く。質問は選択肢形式で日本語で行う
- PR 作成前に Python（pytest / ruff check / ruff format --check / mypy src/ fakes/afsdk/）と Rust（cargo test / cargo clippy --all-targets -- -D warnings / cargo fmt --check）をすべて確認する（Rust 側を変更した場合は python -m pip install -e ".[dev]" で拡張を再ビルド）
- AF SDK の文書は docs-be.aveva.com/api/bundle/af-sdk/page/html/<ページID>.htm の JSON（topic_html）で取得できる（例: M_OSIsoft_AF_PI_PIPoint_RecordedValuesByCount、T_OSIsoft_AF_AFListResults_2）
- PI Server などほかの文書は docs-be.aveva.com/api/search?q=... で検索し、/api/bundle/<bundle>/page/<id>.html で取得する
- pythonnet.github.io は名前解決できないため、raw.githubusercontent.com/pythonnet/pythonnet/master/ のファイルを読む
- OSIsoft.AF.PI と afsdk_fake は循環 import になるため、PI 側では afsdk_fake を関数の中で import している（afsdk_fake.net と afsdk_fake.exceptions は除く）
```
