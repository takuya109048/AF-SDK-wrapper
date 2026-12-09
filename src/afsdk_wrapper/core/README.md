# core（計算処理・データ型）

AF SDK に依存しない、ラッパーのデータ型と純粋関数。Rust 移植の最優先対象。

## 方針

- I/O・外部依存を持たない。`adapters` を import しない（層間の受け渡しは本ディレクトリのデータ型だけで行う）
- データ型は不変とし、Rust の `struct` / `enum` に 1 対 1 で対応させる。Rust へ移行済みの型は `afsdk_wrapper._rust` の PyO3 クラス（`Enum`・`@dataclass(frozen=True)` と同じように使える）、未移行の型は `@dataclass(frozen=True)`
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
| `PointValue` | 1 つの PI Point の単一値: `point_name`, `value: PIValue` | `struct` |
| `ElementInfo` | AF の要素の情報: `name`, `path`（`\\PI System\データベース\要素` の完全なパス）, `description`, `has_children` | `struct` |
| `AttributeInfo` | AF の属性の情報: `name`, `path`（要素のパスに `\|属性` を続けた完全なパス）, `description`, `has_children`, `pi_point`（PI Point データ参照のタグ名。なければ `None`） | `struct`（`pi_point` は `Option<String>`） |
| `AttributeValue` | AF の属性の値: `attribute_path`, `value: PIValue \| None`（値が `null` の属性は `None`） | `struct`（`value` は `Option<PIValue>`） |
| `PointValues` | 1 つの PI Point の値の列: `point_name`, `values: tuple[PIValue, ...]` | `struct` |
| `PointSummaries` | 1 つの PI Point のサマリー: `point_name`, `summaries: Mapping[SummaryType, tuple[PIValue, ...]]` | `struct`（`BTreeMap`） |
| `PointError` | PI Point 単位の失敗: `point_name`, `kind: PointErrorKind`, `message` | `struct` |
| `PointErrorKind` | 失敗の種類: `NOT_FOUND`（PI Point が存在しない）/ `DATA_ERROR`（PI Data Archive からのエラー） | `enum` |
| `ValueResult` / `ValuesResult` / `SummariesResult` | `PointValue \| PointError` / `PointValues \| PointError` / `PointSummaries \| PointError` | `Result<T, PointError>` |
| `SummaryType` | `TOTAL`, `AVERAGE`, `MINIMUM`, `MAXIMUM`, `RANGE`, `STD_DEV`, `POPULATION_STD_DEV`, `COUNT`, `PERCENT_GOOD`。複数指定は `frozenset[SummaryType]` で表す（`AFSummaryTypes` のフラグの合成は使わない） | `enum`（集合は `BTreeSet`） |
| `CalculationBasis` / `TimestampCalculation` / `BoundaryType` / `RetrievalMode` | `AFCalculationBasis` / `AFTimestampCalculation` / `AFBoundaryType` / `AFRetrievalMode` と同じメンバー | `enum` |

- AF SDK の `TotalWithUOM` は単位（UOM）を扱わないため `SummaryType` に含めない
- 品質が Bad の値も結果から除かず、`quality=BAD` の `PIValue` として返す（値は多くの場合 `DigitalState`）

## 純粋関数

| 関数 | 内容 |
| --- | --- |
| `quality_from_status(status: int) -> StatusFlags` | `AFValueStatus` のビット値（0 以上の整数）から `Quality` と `substituted` / `annotated` を求める（ビットの意味は [fakes/afsdk/README.md](../../../fakes/afsdk/README.md) の「値・品質」）。品質ビット（`192` でマスク）が `0` なら `BAD`、`64` なら `QUESTIONABLE`、それ以外（`192` と未定義の `128`）は `GOOD`。負の値は `InvalidArgumentError` |
| `order_results(requested, results)` | 一括取得の結果（順序の保証なし、重複なし）を、要求したタグ名の順に並べる。タグ名は ASCII の大文字・小文字を区別せずに照合する（Rust の `eq_ignore_ascii_case` と同じ。PI の名前の検索は大文字・小文字を区別しないが、ASCII 以外の文字の扱いは文書に記載がないため完全一致とする）。要求に重複があれば同じ結果をそれぞれの位置に置く。結果がないタグ名は、要求したタグ名を `point_name` に持つ `PointError(kind=NOT_FOUND)` にする。同じ名前の結果が複数あれば最初のものを使い、要求にない結果は捨てる |

- 入出力の例は `tests/fixtures/core/` に言語非依存のデータ（JSON）として置き、Python と Rust の両方の実装で同じテストを通す（形式は [tests/fixtures/README.md](../../../tests/fixtures/README.md)）

## 例外

- 基底クラス `AfsdkWrapperError` と、引数の不正を表す `InvalidArgumentError` を core に定義する。adapters の例外はこれらを継承する（[adapters の README](../adapters/README.md) の「例外」）
- core のデータ型は生成時に値を検証し、不正なら `InvalidArgumentError` を送出する（`PIValue.timestamp` がタイムゾーン付きの UTC でない場合など）

## Rust 移行

方針は Rust 優先（.NET に触れない処理はすべて Rust で実装し、`afsdk_wrapper._rust` で公開する）。Python で実装済みの部分は、公開 API（`afsdk_wrapper.core`・`adapters` のクラスとメソッド）と仕様テストを変えずに、PR を分けて Rust へ移す。

| 段階 | 対象 | 状況 |
| --- | --- | --- |
| 1 | `quality_from_status`、`order_results` | 済み（#26、#27） |
| 2 | core のデータ型（`PIValue`、`PointValues`、`PointSummaries`、`PointError`、`ElementInfo` などと列挙型）を PyO3 のクラス（`#[pyclass(frozen)]`）にし、Python の dataclass・`Enum` を置き換える | 列挙型と、文字列・真偽値・列挙型だけを持つ型（`StatusFlags`、`DigitalState`、`PointInfo`、`ElementInfo`、`AttributeInfo`、`PointError`）は済み（`Enum`・dataclass との違いは [crates/afsdk-python/README.md](../../../crates/afsdk-python/README.md)）。`PIValue` とそれを含む型（`PointValue`、`PointValues`、`PointSummaries`、`AttributeValue`）は未着手 |
| 3 | adapters の .NET に触れない処理（`AFTime.UtcSeconds` からの時刻の変換と丸め、`PIPointType` などの列挙の対応表、`AFSummaryTypes` のビットの合成、`AFClient` のパスの検査、引数の検査、一括取得の結果の組み立て）を Rust の関数にし、adapters からは .NET のオブジェクトから取り出した値（数値・文字列など）だけを渡す | 未着手 |

- 移行の各段階で、`tests/fixtures/` の言語非依存データと Python の仕様テストが変わらず通ることを確認する
- 疑似 AF SDK（`fakes/afsdk/`）は開発・テスト専用のため移行の対象外


- 純粋な Rust 実装を [crates/afsdk-core/](../../../crates/afsdk-core/README.md) に置き、[crates/afsdk-python/](../../../crates/afsdk-python/README.md)（内部拡張モジュール `afsdk_wrapper._rust`）経由で Python から呼び出す
- `quality_from_status` と `order_results` は `afsdk_wrapper._rust` 経由で `afsdk-core` の実装に委譲し、公開データ型・例外のインターフェースは変えない
- `tests/fixtures/core/` の言語非依存 JSON データで、Python 公開 API（`afsdk_wrapper.core`）と純粋 Rust クレート（`afsdk-core`）の両方が同じ仕様を満たすことを検証する
