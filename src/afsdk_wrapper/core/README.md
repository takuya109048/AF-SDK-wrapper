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
| `PointColumns` | 1 つの PI Point の値の列指向表現: `point_name`, `timestamps_us`（`int64` `memoryview`）, `values`（`float64` `memoryview`）, `qualities`（`uint8` `memoryview`）, `flags`（`uint8` `memoryview`） | `struct`（連続 `Vec`） |
| `PointSummaries` | 1 つの PI Point のサマリー: `point_name`, `summaries: Mapping[SummaryType, tuple[PIValue, ...]]` | `struct`（`BTreeMap`） |
| `PointError` | PI Point 単位の失敗: `point_name`, `kind: PointErrorKind`, `message` | `struct` |
| `PointErrorKind` | 失敗の種類: `NOT_FOUND`（PI Point が存在しない）/ `DATA_ERROR`（PI Data Archive からのエラー） | `enum` |
| `ValueResult` / `ValuesResult` / `ColumnsResult` / `SummariesResult` | `PointValue \| PointError` / `PointValues \| PointError` / `PointColumns \| PointError` / `PointSummaries \| PointError` | `Result<T, PointError>` |
| `SummaryType` | `TOTAL`, `AVERAGE`, `MINIMUM`, `MAXIMUM`, `RANGE`, `STD_DEV`, `POPULATION_STD_DEV`, `COUNT`, `PERCENT_GOOD`。複数指定は `frozenset[SummaryType]` で表す（`AFSummaryTypes` のフラグの合成は使わない） | `enum`（集合は `BTreeSet`） |
| `CalculationBasis` / `TimestampCalculation` / `BoundaryType` / `RetrievalMode` | `AFCalculationBasis` / `AFTimestampCalculation` / `AFBoundaryType` / `AFRetrievalMode` と同じメンバー | `enum` |

- AF SDK の `TotalWithUOM` は単位（UOM）を扱わないため `SummaryType` に含めない
- 品質が Bad の値も結果から除かず、`quality=BAD` の `PIValue` として返す（値は多くの場合 `DigitalState`）
- `PointColumns` は 1 値ごとに Python の `PIValue` を作らず、Rust の連続配列を Python 標準の読み取り専用 1D `memoryview` としてゼロコピー公開する（外部依存なしで NumPy / Arrow / Polars 等へそのまま渡せる）
  - `timestamps_us`: `format="q"`（`int64`）、UNIX エポックからのマイクロ秒
  - `values`: `format="d"`（`float64`）、数値（`float` / `int` / `bool`）を格納し、非数値（`DigitalState` / `str` / `None`）は `NaN`
  - `qualities`: `format="B"`（`uint8`）、`COLUMN_QUALITY_BAD=0` / `COLUMN_QUALITY_QUESTIONABLE=1` / `COLUMN_QUALITY_GOOD=2`
  - `flags`: `format="B"`（`uint8`）、`COLUMN_FLAG_SUBSTITUTED=1` / `COLUMN_FLAG_ANNOTATED=2` / `COLUMN_FLAG_NUMERIC=4`（数値が格納されている場合に立つ）のビット和

## 純粋関数

| 関数 | 内容 |
| --- | --- |
| `quality_from_status(status: int) -> StatusFlags` | `AFValueStatus` のビット値（0 以上の整数）から `Quality` と `substituted` / `annotated` を求める（ビットの意味は [fakes/afsdk/README.md](../../../fakes/afsdk/README.md) の「値・品質」）。品質ビット（`192` でマスク）が `0` なら `BAD`、`64` なら `QUESTIONABLE`、それ以外（`192` と未定義の `128`）は `GOOD`。負の値は `InvalidArgumentError` |
| `utc_seconds(time: datetime) -> float` | タイムゾーン付きの `datetime`（オフセットは任意）を UNIX エポックからの秒にする（`AFTime(Double)` に渡す値。`timedelta.total_seconds()` と同じ値）。タイムゾーンのない `datetime` は `InvalidArgumentError` |
| `interval_seconds(interval: timedelta) -> float` | `timedelta` を秒にする（`AFTimeSpan` に渡す値。`timedelta.total_seconds()` と同じ値） |
| `datetime_from_utc_seconds(seconds: float) -> datetime` | UNIX エポックからの秒（`AFTime.UtcSeconds`）を、マイクロ秒に偶数丸め（Python の `round()` と同じ）した UTC の `datetime` にする。有限でない値・`datetime` の範囲外は `InvalidArgumentError` |
| `pi_value_from_parts(utc_seconds, value, status) -> PIValue` | AF SDK の値から取り出した時刻（`UtcSeconds`）・値（`float` / `int` / `str` / `bool` / `DigitalState`）・状態（`AFValueStatus` のビット値）から `PIValue` を作る（時刻は `datetime_from_utc_seconds`、品質は `quality_from_status` と同じ） |
| `pi_values_from_parts(utc_seconds, values, statuses) -> tuple[PIValue, ...]` | `pi_value_from_parts` を列でまとめて行う（3 つの列の長さが異なれば `InvalidArgumentError`） |
| `point_values_from_parts(point_name, utc_seconds, values, statuses) -> PointValues` | `pi_values_from_parts` と同じ変換を行い、生成済みの `PIValue` タプルの再検証を省いて `PointValues` を作る |
| `point_columns_from_parts(point_name, utc_seconds, values, statuses) -> PointColumns` | 時刻（`UtcSeconds`）・値（数値または非数値 `str` / `DigitalState` / `None`）・状態から、`PIValue` を生成せずに列指向の `PointColumns` を作る（時刻の丸め・範囲検査・品質判定は `pi_values_from_parts` と同じ） |
| `point_columns_from_buffers(point_name, timestamps_us, values, qualities, flags) -> PointColumns` | C 連続のバイト列／バッファ（`bytes`・`bytearray`・`memoryview`・`array.array` 等、リトルエンディアン `i64` / `f64` / `u8` / `u8`）を検証して一括で `PointColumns` を作る（将来の C# ブリッジ DLL からの O(1) 一括転送の受け口） |
| `point_type_from_af_value(value: int) -> PointType` | AF SDK の `PIPointType` の値（リファレンス記載の数値）を `PointType` にする。対応しない値は `InvalidArgumentError` |
| `summary_type_from_af_value(value: int) -> SummaryType` | `AFSummaryTypes` の 1 つのフラグの値を `SummaryType` にする。対応しない値（`None`、`TotalWithUOM`、複数のフラグの合成など）は `InvalidArgumentError` |
| `summary_types_af_value(types: Iterable[SummaryType]) -> int` | `SummaryType` の集合を `AFSummaryTypes` のフラグの値（ビット和）に合成する。重複は 1 つとみなす。空なら `InvalidArgumentError`、`SummaryType` 以外の要素は `TypeError` |
| `calculation_basis_af_value` / `timestamp_calculation_af_value` / `boundary_type_af_value` / `retrieval_mode_af_value` | `CalculationBasis` / `TimestampCalculation` / `BoundaryType` / `RetrievalMode` を `AFCalculationBasis` / `AFTimestampCalculation` / `AFBoundaryType` / `AFRetrievalMode` の値にする |
| `point_summaries_from_parts(point_name, summary_types, values) -> PointSummaries` | サマリーの結果のキー（`AFSummaryTypes` の 1 つのフラグの値）と値の列（`PIValue` のタプル）の組から、結果の順を保って `PointSummaries` を作る。対応しない値・重複したキー・2 つの列の長さの違いは `InvalidArgumentError` |
| `check_positive(name: str, value: int) -> None` | 正の整数か検査する（`count`・`page_size` など）。0 以下は `InvalidArgumentError`（`<name> must be positive`） |
| `parse_element_path(path: str) -> str` | 要素のパス（AF データベースからの相対パス、`\` 区切り）を検査して返す。空、空の名前、先頭が `\`・`.`・`\|`、または `\|` を含めば `InvalidArgumentError` |
| `parse_attribute_path(path: str) -> tuple[str, str]` | 属性のパス（`要素\|属性`）を最初の `\|` で要素のパスと属性のパスに分けて検査する。`\|` がない、属性のパスが空、属性のパス（`\|` 区切り）に空の名前があるか先頭が `\`・`.`・`\|`、または要素のパスが不正なら `InvalidArgumentError` |
| `parse_asset_path(path: str) -> tuple[str, str \| None]` | `\|` を含めば `parse_attribute_path`、含まなければ `parse_element_path` で検査し、`(要素のパス, 属性のパス)`（要素なら属性のパスは `None`）を返す |
| `order_results(requested, results)` | 一括取得の結果（順序の保証なし、重複なし）を、要求したタグ名の順に並べる。タグ名は ASCII の大文字・小文字を区別せずに照合する（Rust の `eq_ignore_ascii_case` と同じ。PI の名前の検索は大文字・小文字を区別しないが、ASCII 以外の文字の扱いは文書に記載がないため完全一致とする）。要求に重複があれば同じ結果をそれぞれの位置に置く。結果がないタグ名は、要求したタグ名を `point_name` に持つ `PointError(kind=NOT_FOUND)` にする。同じ名前の結果が複数あれば最初のものを使い、要求にない結果は捨てる |

- AF SDK の列挙型の値は、AF SDK のリファレンスの各列挙型のページに記載の数値（[fakes/afsdk/README.md](../../../fakes/afsdk/README.md) の「列挙型（リファレンス記載の値）」）。adapters は .NET の列挙型から `System.Convert.ToInt32` で取り出した値を渡し、AF SDK に渡す列挙型は返された値から列挙型のコンストラクターで作る
- 入出力の例は `tests/fixtures/core/` に言語非依存のデータ（JSON）として置き、Python と Rust の両方の実装で同じテストを通す（形式は [tests/fixtures/README.md](../../../tests/fixtures/README.md)）

## 例外

- 基底クラス `AfsdkWrapperError` と、引数の不正を表す `InvalidArgumentError` を core に定義する。adapters の例外はこれらを継承する（[adapters の README](../adapters/README.md) の「例外」）
- core のデータ型は生成時に値を検証し、不正なら `InvalidArgumentError` を送出する（`PIValue.timestamp` がタイムゾーン付きの UTC でない場合など）

## Rust 移行

方針は Rust 優先（.NET に触れない処理はすべて Rust で実装し、`afsdk_wrapper._rust` で公開する）。目的は Python 実装よりも処理を高速にすること。Python で実装済みの部分は、公開 API（`afsdk_wrapper.core`・`adapters` のクラスとメソッド）と仕様テストを変えずに、PR を分けて Rust へ移す。

| 段階 | 対象 | 状況 |
| --- | --- | --- |
| 1 | `quality_from_status`、`order_results` | 済み（#26、#27） |
| 2 | core のデータ型（列挙型、`StatusFlags`、`DigitalState`、`PointInfo`、`ElementInfo`、`AttributeInfo`、`PointError`、`PIValue`、`PointValue`、`PointValues`、`PointSummaries`、`AttributeValue`）を PyO3 のクラスにし、Python の `Enum`・dataclass を置き換える | 済み（#40、#41、#42）。`Enum`・dataclass との違いは [crates/afsdk-python/README.md](../../../crates/afsdk-python/README.md) |
| 3 | adapters の .NET に触れない処理（`AFTime.UtcSeconds` からの時刻の変換と丸め、`PIPointType` などの列挙の対応表、`AFSummaryTypes` のビットの合成、`AFClient` のパスの検査、引数の検査、一括取得の結果の組み立て）を Rust の関数にし、adapters からは .NET のオブジェクトから取り出した値（数値・文字列など）だけを渡す | 済み（#43、#45、#46）。.NET のオブジェクトの判定（エラーを包んだ値か、`null` か）と、それに基づく分岐は .NET に触れるため adapters に残す |

- 移行の各段階で、`tests/fixtures/` の言語非依存データと Python の仕様テストが変わらず通ることを確認する
- 移行の各段階で、Python 実装（移行前の版）と同じ入力で処理時間を比較し、速くなったことを確認する（計測の条件と結果は PR に記載する）。v0.1.0 と v0.2.0 を疑似 AF SDK で比べた結果、AF SDK の値の変換（10 万件）は約 2 倍速くなった。境界のコスト（.NET の値を Python で取り出す処理、Python の `datetime` などのオブジェクトの生成）が残りの時間の大部分を占める。このため、AF SDK の値から作る `PIValue` は時刻の `datetime` を参照されたときに作り、adapters は .NET のプロパティの参照を 1 値につき 1 回にした（疑似 AF SDK で 10 万件の変換が v0.2.0 の約 2 倍速い）
- 疑似 AF SDK（`fakes/afsdk/`）は開発・テスト専用のため移行の対象外


- 純粋な Rust 実装を [crates/afsdk-core/](../../../crates/afsdk-core/README.md) に置き、[crates/afsdk-python/](../../../crates/afsdk-python/README.md)（内部拡張モジュール `afsdk_wrapper._rust`）経由で Python から呼び出す
- `quality_from_status` と `order_results` は `afsdk_wrapper._rust` 経由で `afsdk-core` の実装に委譲し、公開データ型・例外のインターフェースは変えない
- `tests/fixtures/core/` の言語非依存 JSON データで、Python 公開 API（`afsdk_wrapper.core`）と純粋 Rust クレート（`afsdk-core`）の両方が同じ仕様を満たすことを検証する
