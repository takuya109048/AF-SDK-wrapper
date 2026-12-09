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
| `SummaryType` | `SummaryType` | `Ord` を実装し `BTreeMap` / `BTreeSet` のキーに使える |
| `PointSummaries` | `PointSummaries` | `point_name`, `summaries: BTreeMap<SummaryType, Vec<PIValue>>` |
| `PointErrorKind` | `PointErrorKind` | `NotFound` / `DataError` |
| `PointError` | `PointError` | `point_name`, `kind`, `message` |
| `ValueResult` / `ValuesResult` / `SummariesResult` | 同名型エイリアス | `Result<PointValue, PointError>` / `Result<PointValues, PointError>` / `Result<PointSummaries, PointError>` |
| `CalculationBasis` / `TimestampCalculation` / `BoundaryType` / `RetrievalMode` | 同名 `Enum` | メンバー構成は Python 版と同一 |
| `CoreError` | `AfsdkWrapperError` / `InvalidArgumentError` | `InvalidArgument(String)` |

## 実装済みの純粋関数

- `quality_from_status(status: i64) -> Result<StatusFlags, CoreError>`
- AF SDK の値・規則（`src/af.rs`）: `PointType::from_af_code`、`SummaryType::af_flag` / `from_af_flag`、`summary_types_af_flags`、`CalculationBasis` / `TimestampCalculation` / `BoundaryType` / `RetrievalMode` の `af_code`、`check_element_path`、`split_attribute_path`、`check_positive`（パスは `tests/fixtures/core/af_path.json` で Python 版と一致を確認）
- `UtcTimestamp::from_seconds(seconds: f64) -> Result<UtcTimestamp, CoreError>`（秒をマイクロ秒に偶数丸め）と `UtcTimestamp::as_seconds(self) -> f64`（`tests/fixtures/core/utc_timestamp.json` で Python 版と一致を確認）
- `order_results<T: HasPointName + Clone, S: AsRef<str>>(requested: &[S], results: &[Result<T, PointError>]) -> Vec<Result<T, PointError>>`

## 検証コマンド

リポジトリルートで実行する。

```bash
cargo test
cargo clippy --all-targets -- -D warnings
cargo fmt --check
```
