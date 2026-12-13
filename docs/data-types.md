# データ型

`afsdk_wrapper.core` のデータ型（`PIClient`・`AFClient` の戻り値）。すべて不変で、`Enum`・`@dataclass(frozen=True)` と同じように使える。メソッドは [公開 API](api.md)、例は [使い方ガイド](usage.md) を参照。

- 時刻はすべてタイムゾーン付きの UTC の `datetime`。現地時刻への変換は利用者側で行う
- 一括取得の結果は、成功の型と `PointError` の `Union`（`ValueResult` など）で表す
- データ型は生成時に値を検証し、不正なら `InvalidArgumentError` を送出する（`PIValue.timestamp` がタイムゾーン付きでない場合など）

| 型 | 内容 |
| --- | --- |
| `Quality` | 値の品質: `GOOD` / `QUESTIONABLE` / `BAD` |
| `DigitalState` | デジタルステート（SYSTEM デジタルステートを含む）: `name`, `code` |
| `StatusFlags` | 値の状態から求めた `quality`, `substituted`, `annotated` |
| `PIValue` | 時系列の 1 値: `timestamp`, `value`（`float` / `int` / `str` / `bool` / `DigitalState`）, `quality`, `substituted`, `annotated` |
| `PointType` | PI Point のデータ型（`PIPointType` のうちラッパーが扱うもの） |
| `PointInfo` | PI Point の情報: `name`, `point_type`, `step` |
| `PointValue` | 1 つの PI Point の単一値: `point_name`, `value: PIValue` |
| `ElementInfo` | AF の要素の情報: `name`, `path`（`\\PI System\データベース\要素` の完全なパス）, `description`, `has_children` |
| `AttributeInfo` | AF の属性の情報: `name`, `path`（要素のパスに `\|属性` を続けた完全なパス）, `description`, `has_children`, `pi_point`（PI Point データ参照のタグ名。なければ `None`） |
| `AttributeValue` | AF の属性の値: `attribute_path`, `value: PIValue \| None`（値が `null` の属性は `None`） |
| `PointValues` | 1 つの PI Point の値の列: `point_name`, `values: tuple[PIValue, ...]` |
| `PointColumns` | 1 つの PI Point の値の列指向表現: `point_name`, `timestamps_us`（`int64` `memoryview`）, `values`（`float64` `memoryview`）, `qualities`（`uint8` `memoryview`）, `flags`（`uint8` `memoryview`） |
| `PointSummaries` | 1 つの PI Point のサマリー: `point_name`, `summaries: Mapping[SummaryType, tuple[PIValue, ...]]`（読み取り専用の対応表。生成時に写しを取る） |
| `PointSummaryColumns` | 1 つの PI Point のサマリーの列指向表現: `point_name`, `summaries: Mapping[SummaryType, PointColumns]`（種別ごとに `PointColumns` を持つ読み取り専用の対応表。順は AF SDK の結果の順） |
| `PointError` | PI Point 単位の失敗: `point_name`, `kind: PointErrorKind`, `message` |
| `PointErrorKind` | 失敗の種類: `NOT_FOUND`（PI Point が存在しない）/ `DATA_ERROR`（PI Data Archive からのエラー） |
| `ValueResult` / `ValuesResult` / `ColumnsResult` / `SummariesResult` / `SummaryColumnsResult` | `PointValue \| PointError` / `PointValues \| PointError` / `PointColumns \| PointError` / `PointSummaries \| PointError` / `PointSummaryColumns \| PointError` |
| `SummaryType` | `TOTAL`, `AVERAGE`, `MINIMUM`, `MAXIMUM`, `RANGE`, `STD_DEV`, `POPULATION_STD_DEV`, `COUNT`, `PERCENT_GOOD`。複数指定は `frozenset[SummaryType]` で表す（`AFSummaryTypes` のフラグの合成は使わない） |
| `CalculationBasis` / `TimestampCalculation` / `BoundaryType` / `RetrievalMode` / `PageType` | `AFCalculationBasis` / `AFTimestampCalculation` / `AFBoundaryType` / `AFRetrievalMode` / `PIPageType` と同じメンバー |
| `CursorBoundary` | チャンク・カーソル分割の境界状態: `timestamp_us`（UNIX エポックからのマイクロ秒）, `count_at_timestamp`（その時刻で出力済みの件数。1 以上） |
| `ChunkCursorStep` | 1 チャンク分の境界重複除去・進行判定の結果: `skip_count`（先頭からスキップする件数）, `next_boundary: CursorBoundary \| None`, `has_more`（`max_count` 上限に達し後続ページがあるか） |

- AF SDK の `TotalWithUOM` は単位（UOM）を扱わないため `SummaryType` に含めない
- 品質が Bad の値も結果から除かず、`quality=BAD` の `PIValue` として返す（値は多くの場合 `DigitalState`）
- `PointColumns` は 1 値ごとに Python の `PIValue` を作らず、Rust の連続配列を Python 標準の読み取り専用 1D `memoryview` としてゼロコピー公開する（外部依存なしで NumPy / Arrow / Polars 等へそのまま渡せる）
  - `timestamps_us`: `format="q"`（`int64`）、UNIX エポックからのマイクロ秒
  - `values`: `format="d"`（`float64`）、数値（`float` / `int` / `bool`）を格納し、非数値（`DigitalState` / `str` / `None`）は `NaN`
  - `qualities`: `format="B"`（`uint8`）、`COLUMN_QUALITY_BAD=0` / `COLUMN_QUALITY_QUESTIONABLE=1` / `COLUMN_QUALITY_GOOD=2`
  - `flags`: `format="B"`（`uint8`）、`COLUMN_FLAG_SUBSTITUTED=1` / `COLUMN_FLAG_ANNOTATED=2` / `COLUMN_FLAG_NUMERIC=4`（数値が格納されている場合に立つ）のビット和
- `PointSummaryColumns` は `PointSummaries` の列指向版で、種別ごとの値の列を `PointColumns`（`point_name` は外側と同じ）で持つ。Min / Max の時刻はその種別の `timestamps_us` に入るため、種別ごとに時刻の列が異なることがある
