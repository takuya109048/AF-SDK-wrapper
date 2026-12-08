# core（計算処理・データ型）

AF SDK に依存しない、ラッパーのデータ型と純粋関数。Rust 移植の最優先対象。

## 方針

- I/O・外部依存を持たない。`adapters` を import しない（層間の受け渡しは本ディレクトリのデータ型だけで行う）
- データ型は不変（`@dataclass(frozen=True)` / `Enum`）とし、Rust の `struct` / `enum` に 1 対 1 で写像できる形にする
- 時刻はすべてタイムゾーン付きの UTC の `datetime`。現地時刻への変換は利用者側で行う
- 失敗しうる結果は、成功の型とエラーの型の `Union` で表し、Rust の `Result<T, E>` に対応づける

## データ型

| 型 | 内容 | Rust での表現 |
| --- | --- | --- |
| `Quality` | 値の品質: `GOOD` / `QUESTIONABLE` / `BAD` | `enum` |
| `DigitalState` | デジタルステート（SYSTEM デジタルステートを含む）: `name`, `code` | `struct` |
| `StatusFlags` | 値の状態から求めた `quality`, `substituted`, `annotated` | `struct` |
| `PIValue` | 時系列の 1 値: `timestamp`, `value`（`float` / `int` / `str` / `bool` / `DigitalState`）, `quality`, `substituted`, `annotated` | `struct`（`value` は `enum`） |
| `PointType` | PI Point のデータ型（`PIPointType` のうちラッパーが扱うもの） | `enum` |
| `PointInfo` | PI Point の情報: `name`, `point_type`, `step` | `struct` |
| `PointValues` | 1 つの PI Point の値の列: `point_name`, `values: tuple[PIValue, ...]` | `struct` |
| `PointSummaries` | 1 つの PI Point のサマリー: `point_name`, `summaries: Mapping[SummaryType, tuple[PIValue, ...]]` | `struct`（`BTreeMap`） |
| `PointError` | PI Point 単位の失敗: `point_name`, `kind: PointErrorKind`, `message` | `struct` |
| `PointErrorKind` | 失敗の種類: `NOT_FOUND`（PI Point が存在しない）/ `DATA_ERROR`（PI Data Archive からのエラー） | `enum` |
| `ValuesResult` / `SummariesResult` | `PointValues \| PointError` / `PointSummaries \| PointError` | `Result<T, PointError>` |
| `SummaryType` | `TOTAL`, `AVERAGE`, `MINIMUM`, `MAXIMUM`, `RANGE`, `STD_DEV`, `POPULATION_STD_DEV`, `COUNT`, `PERCENT_GOOD`。複数指定は `frozenset[SummaryType]` で表す（`AFSummaryTypes` のフラグの合成は使わない） | `enum`（集合は `BTreeSet`） |
| `CalculationBasis` / `TimestampCalculation` / `BoundaryType` | `AFCalculationBasis` / `AFTimestampCalculation` / `AFBoundaryType` と同じメンバー | `enum` |

- AF SDK の `TotalWithUOM` は単位（UOM）を扱わないため `SummaryType` に含めない
- 品質が Bad の値も結果から除かず、`quality=BAD` の `PIValue` として返す（値は多くの場合 `DigitalState`）

## 純粋関数

| 関数 | 内容 |
| --- | --- |
| `quality_from_status(status: int) -> StatusFlags` | `AFValueStatus` のビット値から `Quality` と `substituted` / `annotated` を求める（ビットの意味は [fakes/afsdk/README.md](../../../fakes/afsdk/README.md) の「値・品質」） |
| `order_results(requested, results)` | 一括取得の結果（順序の保証なし、重複なし）を、要求したタグ名の順に並べる。タグ名は大文字・小文字を区別せずに照合する。要求に重複があれば同じ結果をそれぞれの位置に置く。結果がないタグ名は `PointError(kind=NOT_FOUND)` にする |

- 入出力の例は `tests/fixtures/` に言語非依存のデータ（JSON）として置き、Python と Rust の両方の実装で同じテストを通す
