# afsdk-core（core の Rust 実装）

[src/afsdk_wrapper/core/](../../src/afsdk_wrapper/core/README.md) の純粋なドメインロジック・データ型の Rust 実装。

## 方針

- I/O・外部依存を持たない純粋な Rust クレート（`[dependencies]` は空。JSON fixture の検証に使う `serde` / `serde_json` は `[dev-dependencies]` のみ）
- 仕様の正は [src/afsdk_wrapper/core/README.md](../../src/afsdk_wrapper/core/README.md) とし、データ型・純粋関数を 1 対 1 で対応づける
- [tests/fixtures/core/](../../tests/fixtures/README.md) の言語非依存 JSON データを使って、Python 版との等価性を統合テストで検証する
- Python から呼び出すためのバインディング（PyO3 / maturin）は本クレートに含めず、[crates/afsdk-python/](../afsdk-python/README.md) に分離する（本クレートを Python ランタイムに依存させないため）

## データ型と Python 版との対応

| Rust の型 | Python 版（`afsdk_wrapper.core`） | 補足 |
| --- | --- | --- |
| `UtcTimestamp` | UTC の `datetime` | UNIX エポックからのマイクロ秒（`i64`）。外部クレートに依存せず、adapters のマイクロ秒精度に合わせる |
| `Quality` | `Quality` | `Good` / `Questionable` / `Bad` |
| `StatusFlags` | `StatusFlags` | `quality`, `substituted`, `annotated` |
| `DigitalState` | `DigitalState` | `name`, `code: i64` |
| `PIValueData` | `PIValueData` | `Float(f64)` / `Int(i64)` / `String(String)` / `Bool(bool)` / `DigitalState(DigitalState)` |
| `PIValue` | `PIValue` | `timestamp: UtcTimestamp`, `value`, `quality`, `substituted`, `annotated`。`PIValue::new` は既定値（`Good`, `false`, `false`）を設定 |
| `PointType` | `PointType` | `Null` 〜 `Blob` |
| `PointInfo` | `PointInfo` | `name`, `point_type`, `step` |
| `PointValue` | `PointValue` | `point_name`, `value: PIValue` |
| `ElementInfo` | `ElementInfo` | `name`, `path`, `description`, `has_children` |
| `AttributeInfo` | `AttributeInfo` | `name`, `path`, `description`, `has_children`, `pi_point: Option<String>` |
| `AttributeValue` | `AttributeValue` | `attribute_path`, `value: Option<PIValue>` |
| `PointValues` | `PointValues` | `point_name`, `values: Vec<PIValue>` |
| `PointColumns` | `PointColumns` | `point_name`, `timestamps_us: Vec<i64>`, `values: Vec<f64>`, `qualities: Vec<u8>`, `flags: Vec<u8>`（`COLUMN_QUALITY_*` / `COLUMN_FLAG_*` 定数） |
| `SummaryType` | `SummaryType` | `Ord` を実装し `BTreeMap` / `BTreeSet` のキーに使える |
| `PointSummaries` | `PointSummaries` | `point_name`, `summaries: BTreeMap<SummaryType, Vec<PIValue>>` |
| `PointSummaryColumns` | `PointSummaryColumns` | `point_name`, `summaries: Vec<(SummaryType, PointColumns)>`（AF SDK の結果の順を保つ。各列の `point_name` は外側と同じ。`PartialEq` は Python 版と同じく種別の順に依らず比較） |
| `PointErrorKind` | `PointErrorKind` | `NotFound` / `DataError` |
| `PointError` | `PointError` | `point_name`, `kind`, `message` |
| `ValueResult` / `ValuesResult` / `ColumnsResult` / `SummariesResult` / `SummaryColumnsResult` | 同名型エイリアス | `Result<PointValue, PointError>` / `Result<PointValues, PointError>` / `Result<PointColumns, PointError>` / `Result<PointSummaries, PointError>` / `Result<PointSummaryColumns, PointError>` |
| `CalculationBasis` / `TimestampCalculation` / `BoundaryType` / `RetrievalMode` / `PageType` | 同名 `Enum` | メンバー構成は Python 版と同一 |
| `CursorBoundary` / `ChunkCursorStep` | 同名データ型 | チャンク・カーソル境界重複除去の入力・結果（`src/chunking.rs`） |
| `CoreError` | `AfsdkWrapperError` / `InvalidArgumentError` | `InvalidArgument(String)` |

## 実装済みの純粋関数

- `quality_from_status(status: i64) -> Result<StatusFlags, CoreError>`
- `micros_to_seconds(micros: i128) -> f64`（任意の `i128` マイクロ秒を単一丸めの IEEE 754 `f64` 秒へ変換し、`timedelta.min`〜`timedelta.max` 全域で Python の `timedelta.total_seconds()` と一致する）
- `UtcTimestamp::from_seconds(seconds: f64) -> Result<UtcTimestamp, CoreError>`（秒をマイクロ秒に偶数丸め）と `UtcTimestamp::as_seconds(self) -> f64`（`tests/fixtures/core/utc_timestamp.json` で Python 版と一致を確認）
- `UtcTimestamp::check_civil_range(self) -> Result<(), CoreError>`（Python の `datetime` の範囲（1 年 1 月 1 日〜9999 年 12 月 31 日）に収まるかを暦分解なしで検査する。範囲外は `CoreError`）
- `UtcTimestamp::to_civil(self) -> Result<CivilDateTime, CoreError>`（UTC の暦の日時（年・月・日・時・分・秒・マイクロ秒）に分解する。Python の `datetime` の範囲（1 年 1 月 1 日〜9999 年 12 月 31 日）の外は `CoreError`。`utc_timestamp.json` の `civil_cases` / `civil_error_cases`）
- `PointType::from_af_value(value: i64) -> Result<PointType, CoreError>`、`SummaryType::from_af_value`、`summary_types_af_value(types) -> Result<i64, CoreError>`、各列挙型（`PageType` を含む）の `af_value(self) -> i64`（AF SDK の列挙型の値との対応。`src/af_codes.rs`、`tests/fixtures/core/af_enum_values.json` で Python 版と一致を確認）
- `summary_types_from_af_values(values: &[i64]) -> Result<Vec<SummaryType>, CoreError>`（サマリーの結果のキー。重複は `CoreError`）
- `check_positive`、`check_monotonic_times`（`AFTime.UtcSeconds` の列が単調（非減少または非増加）か。`src/validation.rs`）、`element_path`、`attribute_path`、`asset_path`（`AssetPath` を返す。`src/validation.rs`、`tests/fixtures/core/validation.json` で Python 版と一致を確認）
- `pack_column_entry` / `point_columns_from_parts` / `point_columns_from_le_bytes` / `point_columns_batch_from_le_bytes` / `decode_le_batch_columns` / `slice_point_columns` / `reverse_point_columns` / `concat_point_columns` / `concat_column_slices`（列指向 `PointColumns` の組み立て・リトルエンディアンバイト列および CSR 複数タグ結合バッファからの検証付きデコード・部分スライス・逆順化・複数チャンクの連続結合。`src/columns.rs`、`tests/fixtures/core/point_columns.json`・`tests/fixtures/core/point_columns_batch.json`・`tests/fixtures/core/chunking.json` で Python 版と一致を確認）
- `point_summary_columns_from_parts` / `point_summary_columns_from_value_parts`（全種別の値を 1 本の列と種別ごとの件数で受け取る版。検査は `plan_summary_value_parts`）/ `concat_point_summary_columns` / `plan_summary_columns_concat`（先頭チャンクの重複種別と各チャンク内側列の `point_name` も検査）/ `check_summary_column_name` / `plan_summary_entry_groups`（連続する同一 PI Point 名のエントリーは同じ種別集合の結果群が並ぶ前提で、名前の変化または種別の重複でグループを区切る）/ `point_summary_columns_batch_from_le_bytes`（サマリーの CSR バッチのエントリーを 1 タグ分ずつに分けてデコードする処理を含む。サマリーの列指向 `PointSummaryColumns` の組み立てと、時間窓ごとのチャンクの種別ごとの結合。時刻の重複除去はしない。`src/columns.rs`、`tests/fixtures/core/summary_columns.json` で Python 版と一致を確認）
- `plan_time_window_count` / `plan_time_window_count_with_min_last`（O(1) 算術）/ `plan_time_windows` / `plan_time_windows_with_min_last` / `advance_chunk_cursor` / `check_interpolated_window` / `check_summary_window`（時間窓分割計画〔`i128` マイクロ秒幅により `timedelta.max` まで対応〕・カーソル境界の重複除去と進行停滞／累計オーバーフロー検出・内挿値およびサマリーの時間窓分割条件の検査。`src/chunking.rs`、`tests/fixtures/core/chunking.json` で Python 版と一致を確認）
- `order_results<T: HasPointName + Clone, S: AsRef<str>>(requested: &[S], results: &[Result<T, PointError>]) -> Vec<Result<T, PointError>>`、`order_result_indices<S1: AsRef<str>, S2: AsRef<str>>(requested: &[S1], result_names: &[S2]) -> Vec<Result<usize, PointError>>`（照合は ASCII 大文字・小文字無視の借用キーで行い、キーの小文字化コピーを避ける）

## 大規模データ取得への対応状況

Step 2 の純粋処理（`PageType`・`plan_time_windows`・`advance_chunk_cursor`・`slice_point_columns`・`concat_point_columns`）、Step 3 の純粋処理（複数タグ CSR 結合バッファの検証・デコード `point_columns_batch_from_le_bytes` / `decode_le_batch_columns`）、Step 5 の純粋処理（`PointSummaryColumns` の組み立て・結合・CSR バッチのデコード、`plan_time_windows_with_min_last`、`check_summary_window`、`check_monotonic_times`）はすべて外部依存ゼロで本クレートに実装済み。`tests/fixtures/core/` の言語非依存 JSON で Python 版との等価性を検証している。詳細は [src/afsdk_wrapper/core/README.md](../../src/afsdk_wrapper/core/README.md) と [docs/large-data-retrieval-design.md](../../docs/large-data-retrieval-design.md) を参照。

## 検証コマンド

リポジトリルートで実行する。

```bash
cargo test
cargo clippy --all-targets -- -D warnings
cargo fmt --check
```
