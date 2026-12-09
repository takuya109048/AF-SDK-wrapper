# core（計算処理・データ型）

AF SDK に依存しない、ラッパーのデータ型と純粋関数。Rust 移植の最優先対象。

## 方針

- I/O・外部依存を持たない。`adapters` を import しない（層間の受け渡しは本ディレクトリのデータ型だけで行う）
- データ型は不変とし、Rust の `struct` / `enum` に 1 対 1 で対応させる。すべて `afsdk_wrapper._rust` の PyO3 クラスで、`Enum`・`@dataclass(frozen=True)` と同じように使える（違いは [crates/afsdk-python/README.md](../../../crates/afsdk-python/README.md)）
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
| `utc_seconds(time: datetime) -> float` | タイムゾーン付きの `datetime`（オフセットは任意）を UNIX エポックからの秒にする（`AFTime(Double)` に渡す値。`timedelta.total_seconds()` と同じ値）。タイムゾーンのない `datetime` は `InvalidArgumentError` |
| `interval_seconds(interval: timedelta) -> float` | `timedelta` を秒にする（`AFTimeSpan` に渡す値。`timedelta.total_seconds()` と同じ値） |
| `datetime_from_utc_seconds(seconds: float) -> datetime` | UNIX エポックからの秒（`AFTime.UtcSeconds`）を、マイクロ秒に偶数丸め（Python の `round()` と同じ）した UTC の `datetime` にする。有限でない値・`datetime` の範囲外は `InvalidArgumentError` |
| `pi_value_from_parts(utc_seconds, value, status) -> PIValue` | AF SDK の値から取り出した時刻（`UtcSeconds`）・値（`float` / `int` / `str` / `bool` / `DigitalState`）・状態（`AFValueStatus` のビット値）から `PIValue` を作る（時刻は `datetime_from_utc_seconds`、品質は `quality_from_status` と同じ） |
| `pi_values_from_parts(utc_seconds, values, statuses) -> tuple[PIValue, ...]` | `pi_value_from_parts` を列でまとめて行う（3 つの列の長さが異なれば `InvalidArgumentError`） |
| `point_type_from_af_code(code: int) -> PointType` | `PIPointType` の数値（リファレンス記載の値）から `PointType` を求める。未知の数値は `InvalidArgumentError` |
| `summary_types_af_flags(types: Iterable[SummaryType]) -> int` | サマリー種別の集合を `AFSummaryTypes` のフラグの値（ビット和）にする。空なら `InvalidArgumentError` |
| `summary_type_from_af_flag(flag: int) -> SummaryType` | `AFSummaryTypes` の 1 つのフラグの値から `SummaryType` を求める。それ以外は `InvalidArgumentError` |
| `af_code(member) -> int` | `CalculationBasis` / `TimestampCalculation` / `BoundaryType` / `RetrievalMode` に対応する AF SDK の列挙型の数値（リファレンス記載の値）。それ以外の型は `TypeError` |
| `check_element_path(path: str) -> None` | AF データベースからの要素の相対パス（`Area1\Pump01`）を検査する。先頭が `\`・`.`・`\|`、空の名前、`\|` を含む場合は `InvalidArgumentError`（例は `tests/fixtures/core/af_path.json`） |
| `split_attribute_path(path: str) -> tuple[str, str]` | 属性の相対パス（`Area1\Pump01\|Flow\|High Limit`）を要素のパスと属性のパスに分けて検査する。`\|` がない・属性のパスが空・各部分が不正なら `InvalidArgumentError` |
| `check_positive(name: str, value: int) -> None` | 正の値であることを検査する（`count`・`page_size` など）。0 以下なら `InvalidArgumentError`（`"<name> must be positive"`） |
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
| 2 | core のデータ型（列挙型、`StatusFlags`、`DigitalState`、`PointInfo`、`ElementInfo`、`AttributeInfo`、`PointError`、`PIValue`、`PointValue`、`PointValues`、`PointSummaries`、`AttributeValue`）を PyO3 のクラスにし、Python の `Enum`・dataclass を置き換える | 済み（#40、#41、#42）。`Enum`・dataclass との違いは [crates/afsdk-python/README.md](../../../crates/afsdk-python/README.md) |
| 3 | adapters の .NET に触れない処理（`AFTime.UtcSeconds` からの時刻の変換と丸め、`PIPointType` などの列挙の対応表、`AFSummaryTypes` のビットの合成、`AFClient` のパスの検査、引数の検査、一括取得の結果の組み立て）を Rust の関数にし、adapters からは .NET のオブジェクトから取り出した値（数値・文字列など）だけを渡す | 時刻と値の変換（`utc_seconds`、`interval_seconds`、`datetime_from_utc_seconds`、`pi_value_from_parts`、`pi_values_from_parts`）は済み（#43）。列挙の対応表・フラグの合成・パスと引数の検査（`point_type_from_af_code`、`summary_types_af_flags`、`summary_type_from_af_flag`、`af_code`、`check_element_path`、`split_attribute_path`、`check_positive`）も済み。adapters には .NET の値の取り出し・.NET の型の生成・例外の変換・一括取得のエラーを包んだ値の判定（.NET の型の判定が必要）が残る |

- 移行の各段階で、`tests/fixtures/` の言語非依存データと Python の仕様テストが変わらず通ることを確認する
- 疑似 AF SDK（`fakes/afsdk/`）は開発・テスト専用のため移行の対象外


- 純粋な Rust 実装を [crates/afsdk-core/](../../../crates/afsdk-core/README.md) に置き、[crates/afsdk-python/](../../../crates/afsdk-python/README.md)（内部拡張モジュール `afsdk_wrapper._rust`）経由で Python から呼び出す
- `quality_from_status` と `order_results` は `afsdk_wrapper._rust` 経由で `afsdk-core` の実装に委譲し、公開データ型・例外のインターフェースは変えない
- `tests/fixtures/core/` の言語非依存 JSON データで、Python 公開 API（`afsdk_wrapper.core`）と純粋 Rust クレート（`afsdk-core`）の両方が同じ仕様を満たすことを検証する
