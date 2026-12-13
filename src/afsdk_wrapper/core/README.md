# core（計算処理・データ型）

AF SDK に依存しない、ラッパーのデータ型と純粋関数。Rust 移植の最優先対象。

## 方針

- I/O・外部依存を持たない。`adapters` を import しない（層間の受け渡しは本ディレクトリのデータ型だけで行う）
- データ型は不変とし、Rust の `struct` / `enum` に 1 対 1 で対応させる。すべて `afsdk_wrapper._rust` の PyO3 クラスで、`Enum`・`@dataclass(frozen=True)` と同じように使える（違いは [crates/afsdk-python/README.md](../../../crates/afsdk-python/README.md)）
- 失敗しうる結果は、成功の型とエラーの型の `Union` で表し、Rust の `Result<T, E>` に対応づける

## データ型

公開データ型の一覧と意味は [docs/data-types.md](../../../docs/data-types.md)。Rust での表現（`struct` / `enum` との対応）は [crates/afsdk-core/README.md](../../../crates/afsdk-core/README.md) の型の対応表、PyO3 のクラスと `Enum`・dataclass の違いは [crates/afsdk-python/README.md](../../../crates/afsdk-python/README.md)。

## 純粋関数

| 関数 | 内容 |
| --- | --- |
| `quality_from_status(status: int) -> StatusFlags` | `AFValueStatus` のビット値（0 以上の整数）から `Quality` と `substituted` / `annotated` を求める（ビットの意味は [fakes/afsdk/README.md](../../../fakes/afsdk/README.md) の「値・品質」）。品質ビット（`192` でマスク）が `0` なら `BAD`、`64` なら `QUESTIONABLE`、それ以外（`192` と未定義の `128`）は `GOOD`。負の値は `InvalidArgumentError` |
| `utc_seconds(time: datetime) -> float` | タイムゾーン付きの `datetime`（オフセットは任意）を UNIX エポックからの秒にする（`AFTime(Double)` に渡す値。`(time - epoch).total_seconds()` と同じ値）。タイムゾーンのない `datetime`（`tzinfo is None` または `utcoffset() is None`）は `InvalidArgumentError` |
| `interval_seconds(interval: timedelta) -> float` | `timedelta` を秒にする（`AFTimeSpan` に渡す値。`timedelta.min`〜`timedelta.max` 全域で `timedelta.total_seconds()` と同じ値） |
| `datetime_from_utc_seconds(seconds: float) -> datetime` | UNIX エポックからの秒（`AFTime.UtcSeconds`）を、マイクロ秒に偶数丸め（Python の `round()` と同じ）した UTC の `datetime` にする。有限でない値・`datetime` の範囲外は `InvalidArgumentError` |
| `pi_value_from_parts(utc_seconds, value, status) -> PIValue` | AF SDK の値から取り出した時刻（`UtcSeconds`）・値（`float` / `int` / `str` / `bool` / `DigitalState`）・状態（`AFValueStatus` のビット値）から `PIValue` を作る（時刻は `datetime_from_utc_seconds`、品質は `quality_from_status` と同じ） |
| `pi_values_from_parts(utc_seconds, values, statuses) -> tuple[PIValue, ...]` | `pi_value_from_parts` を列でまとめて行う（3 つの列の長さが異なる場合や変換中にリスト長が変わった場合は `InvalidArgumentError`） |
| `point_values_from_parts(point_name, utc_seconds, values, statuses) -> PointValues` | `pi_values_from_parts` と同じ変換を行い、生成済みの `PIValue` タプルの再検証を省いて `PointValues` を作る |
| `point_columns_from_parts(point_name, utc_seconds, values, statuses) -> PointColumns` | 時刻（`UtcSeconds`）・値（数値または非数値 `str` / `DigitalState` / `None`）・状態から、`PIValue` を生成せずに列指向の `PointColumns` を作る（時刻の丸め・範囲検査・品質判定は `pi_values_from_parts` と同じ） |
| `point_columns_from_buffers(point_name, timestamps_us, values, qualities, flags) -> PointColumns` | C 連続のバイト列／バッファ（`bytes`・`bytearray`・`memoryview`・`array.array` 等、リトルエンディアン `i64` / `f64` / `u8` / `u8`）を検証して一括で `PointColumns` を作る（C# ブリッジ DLL からの O(1) 一括転送の受け口） |
| `point_columns_batch_from_buffers(point_names, offsets, timestamps_us, values, qualities, flags) -> tuple[PointColumns, ...]` | C 連続の CSR 結合バッファ（`offsets` は長さ `len(point_names) + 1` のリトルエンディアン `i64` で先頭 `0`・単調非減少・末尾が総イベント数。4 本の列バッファは `point_columns_from_buffers` と同一レイアウト）を検証し、1 回の境界呼び出しで複数タグ分の `PointColumns` のタプルへデコードする（複数タグ一括パックの受け口） |
| `point_type_from_af_value(value: int) -> PointType` | AF SDK の `PIPointType` の値（リファレンス記載の数値）を `PointType` にする。対応しない値は `InvalidArgumentError` |
| `summary_type_from_af_value(value: int) -> SummaryType` | `AFSummaryTypes` の 1 つのフラグの値を `SummaryType` にする。対応しない値（`None`、`TotalWithUOM`、複数のフラグの合成など）は `InvalidArgumentError` |
| `summary_types_af_value(types: Iterable[SummaryType]) -> int` | `SummaryType` の集合を `AFSummaryTypes` のフラグの値（ビット和）に合成する。重複は 1 つとみなす。空なら `InvalidArgumentError`、`SummaryType` 以外の要素は `TypeError` |
| `calculation_basis_af_value` / `timestamp_calculation_af_value` / `boundary_type_af_value` / `retrieval_mode_af_value` / `page_type_af_value` | `CalculationBasis` / `TimestampCalculation` / `BoundaryType` / `RetrievalMode` / `PageType` を `AFCalculationBasis` / `AFTimestampCalculation` / `AFBoundaryType` / `AFRetrievalMode` / `PIPageType` の値にする |
| `point_summaries_from_parts(point_name, summary_types, values) -> PointSummaries` | サマリーの結果のキー（`AFSummaryTypes` の 1 つのフラグの値）と値の列（`PIValue` のタプル）の組から、結果の順を保って `PointSummaries` を作る。対応しない値・重複したキー・2 つの列の長さの違いは `InvalidArgumentError` |
| `point_summary_columns_from_parts(point_name, summary_types, columns) -> PointSummaryColumns` | `point_summaries_from_parts` の列指向版。キーと `PointColumns` の列の組から、結果の順を保って `PointSummaryColumns` を作る。対応しない値・重複したキー・2 つの列の長さの違い・列の `point_name` の違いは `InvalidArgumentError`、`PointColumns` 以外の要素は `TypeError` |
| `point_summary_columns_from_value_parts(point_name, summary_types, counts, utc_seconds, values, statuses) -> PointSummaryColumns` | サマリーの全種別の値を 1 本の列（時刻・値・状態）にまとめたものと、種別ごとの件数 `counts` から、1 回の境界呼び出しで `PointSummaryColumns` を作る（種別ごとの変換は `point_columns_from_parts` と同じ。C# ブリッジがないときにサマリーの結果を列にする受け口）。`summary_types` と `counts` の長さの違い・負の件数・件数の合計と値の数の違い・3 つの列の長さの違い・対応しない値・重複したキーは `InvalidArgumentError` |
| `point_summary_columns_batch_from_buffers(point_names, summary_types, offsets, timestamps_us, values, qualities, flags) -> tuple[PointSummaryColumns, ...]` | サマリーの CSR 結合バッファ（`point_columns_batch_from_buffers` と同じレイアウトに、エントリーごとのサマリー種別の値 `summary_types` を加えたもの）を検証し、1 回の境界呼び出しで 1 タグ分ずつの `PointSummaryColumns` のタプルへデコードする（C# ブリッジのサマリーの一括パックの受け口）。連続するエントリーは、PI Point 名が変わるか、同じ種別が現在のタグに既にあれば次のタグの結果とみなす。長さの違い・対応しない種別の値・不正なバッファは `InvalidArgumentError` |
| `check_positive(name: str, value: int) -> None` | 正の整数か検査する（`count`・`page_size` など）。0 以下は `InvalidArgumentError`（`<name> must be positive`）、`bool` や整数以外は `TypeError` |
| `check_monotonic_times(utc_seconds: Sequence[float]) -> None` | 時刻（`AFTime.UtcSeconds`）の列が単調（非減少または非増加。同じ時刻の連続は向きに数えない）か検査する（`interpolated_values_at_times` を分割する前に列全体で行う。AF SDK の `InterpolatedValuesAtTimes` は単調でない列で `ArgumentException`）。有限でない値は `InvalidArgumentError`（`times must be finite`）、向きが変われば `InvalidArgumentError`（`times must be monotonic`） |
| `parse_element_path(path: str) -> str` | 要素のパス（AF データベースからの相対パス、`\` 区切り）を検査して返す。空、空の名前、先頭が `\`・`.`・`\|`、または `\|` を含めば `InvalidArgumentError` |
| `parse_attribute_path(path: str) -> tuple[str, str]` | 属性のパス（`要素\|属性`）を最初の `\|` で要素のパスと属性のパスに分けて検査する。`\|` がない、属性のパスが空、属性のパス（`\|` 区切り）に空の名前があるか先頭が `\`・`.`・`\|`、または要素のパスが不正なら `InvalidArgumentError` |
| `parse_asset_path(path: str) -> tuple[str, str \| None]` | `\|` を含めば `parse_attribute_path`、含まなければ `parse_element_path` で検査し、`(要素のパス, 属性のパス)`（要素なら属性のパスは `None`）を返す |
| `order_results(requested, results)` / `order_result_indices(requested, result_names)` | 一括取得の結果（順序の保証なし、重複なし）を、要求したタグ名の順に並べる（`order_result_indices` は対応するインデックスまたは `PointError(kind=NOT_FOUND)` の列を返す）。タグ名は ASCII の大文字・小文字を区別せずに照合する（Rust の `eq_ignore_ascii_case` と同じ。PI の名前の検索は大文字・小文字を区別しないが、ASCII 以外の文字の扱いは文書に記載がないため完全一致とする）。要求に重複があれば同じ結果をそれぞれの位置に置く。結果がないタグ名は、要求したタグ名を `point_name` に持つ `PointError(kind=NOT_FOUND)` にする。同じ名前の結果が複数あれば最初のものを使い、要求にない結果は捨てる。単独の `str` / `bytes` / `bytearray` を渡すと `TypeError` |
| `plan_time_windows(start: datetime, end: datetime, window: timedelta, *, min_last_window: timedelta \| None = None) -> tuple[tuple[datetime, datetime], ...]` | タイムゾーン付きの `start`〜`end` を幅 `window`（正の `timedelta`）の連続した UTC の部分時間範囲に分割する。`start > end`（降順）では `start` から `end` へ向かって降順の窓を返し、`start == end` では `((start_utc, end_utc),)` の 1 窓を返す。`min_last_window` を指定すると、末尾の窓の幅がそれより短い間は直前の窓に結合する（窓が 1 つになるまで。サマリーの EventWeighted で末尾の窓が 1 区間だけになるのを避ける）。タイムゾーンなし（`utcoffset() is None` を含む）・UTC 換算で西暦 1〜9999 年外・`window <= 0`・`min_last_window <= 0`・窓数が上限（1,000,000）を超える場合は `InvalidArgumentError` |
| `check_interpolated_window(start, end, interval, window) -> None` | `interpolated_values` を時間窓 `window` で分割できるか検査する。タイムゾーンなしまたは西暦 1〜9999 年外の時刻、`window <= 0`、`interval == 0`、正の `interval` で `start > end`・負の `interval` で `start < end`、`window` が `\|interval\|` の整数倍でない場合は `InvalidArgumentError` |
| `check_summary_window(start, end, duration, window, basis) -> timedelta \| None` | `summaries` を時間窓 `window` で分割できるか検査する。タイムゾーンなしまたは西暦 1〜9999 年外の時刻、`window <= 0`、`duration == 0`、`duration` が正なら `start <= end`・負なら `start >= end`（時刻の向きと符号が一致）、`window` が `\|duration\|` の整数倍でなければ `InvalidArgumentError`。`basis` がイベント重み付け（`EVENT_WEIGHTED` 系の 4 つ）なら `window >= 2\|duration\|` も要求し、`plan_time_windows` の `min_last_window` に渡す `2\|duration\|` を返す（AF SDK はイベント重み付けで区間が 1 つだけの場合に前後のイベントを使わないため、分割しない結果と同じにするには各窓に 2 区間以上が要る）。それ以外は `None` |
| `advance_chunk_cursor(timestamps_us, previous=None, *, descending=False, max_count=None) -> ChunkCursorStep` | チャンクのタイムスタンプ列（1D C 連続ネイティブ `int64` バッファ〔`itemsize == 8`: `PointColumns.timestamps_us`・`array.array("q")`・`memoryview.cast("q")`・`numpy.int64` など〕または `Sequence[int]`）と前回境界 `previous` から、先頭の重複スキップ件数・次境界・`max_count` 継続有無を計算する。`bytes` / `bytearray` や `int64` 以外のバッファ（`array.array("i")` や Windows の `array.array("l")` を含む）は `TypeError`。前回境界より過去（降順なら未来）の要素と、前回境界時刻と一致する先頭最大 `count_at_timestamp` 件をスキップする。`max_count` 指定時に取得件数が `max_count` 以上かつ新要素が 0 件または境界時刻の累計件数が `max_count` 以上でカーソルが進行できない場合、または累計件数が桁あふれする場合は `InvalidArgumentError` |
| `slice_point_columns(columns: PointColumns, start: int, end: int \| None = None) -> PointColumns` | `PointColumns` の `[start, end)` 部分列を、再検証なしの連続スライスコピーで作る（`start == 0` かつ `end == len(columns)` なら同じオブジェクトを返す）。負数・`start > end`・範囲外は `InvalidArgumentError` |
| `reverse_point_columns(columns: PointColumns) -> PointColumns` | `PointColumns` の全列を逆順にした新しい `PointColumns` を返す（0 件・1 件なら同じオブジェクトを返す） |
| `concat_point_columns(chunks: Iterable[PointColumns]) -> PointColumns` | 同一 `point_name` の複数 `PointColumns` を 1 本の連続配列へ結合する（1 件のみならそのまま返す）。空列または `point_name` 不一致は `InvalidArgumentError` |
| `concat_point_summary_columns(chunks: Iterable[PointSummaryColumns]) -> PointSummaryColumns` | 同一 `point_name`・同じ種別の集合（順は問わない）の複数 `PointSummaryColumns` を、種別ごとに窓の順で連続結合する（種別の順は最初のチャンクに従う。時刻の重複除去はしない。1 件のみならそのまま返す）。空列・`point_name` の不一致・種別の集合の不一致は `InvalidArgumentError` |

- AF SDK の列挙型の値は、AF SDK のリファレンスの各列挙型のページに記載の数値（[fakes/afsdk/README.md](../../../fakes/afsdk/README.md) の「列挙型（リファレンス記載の値）」）。adapters は .NET の列挙型から `System.Convert.ToInt32` で取り出した値を渡し、AF SDK に渡す列挙型は返された値から列挙型のコンストラクターで作る
- 入出力の例は `tests/fixtures/core/` に言語非依存のデータ（JSON）として置き、Python と Rust の両方の実装で同じテストを通す（形式は [tests/fixtures/README.md](../../../tests/fixtures/README.md)）

## 例外

- 基底クラス `AfsdkWrapperError` と、引数の不正を表す `InvalidArgumentError` を core に定義する。adapters の例外はこれらを継承する（一覧は [docs/api.md](../../../docs/api.md) の「例外」）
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

## 大規模データ取得への対応状況

大規模データ取得の全体設計と段階計画は [docs/large-data-retrieval-design.md](../../../docs/large-data-retrieval-design.md) を参照。core で担当する純粋処理（Step 2: `PageType`・`plan_time_windows`・`advance_chunk_cursor`・`slice_point_columns`・`concat_point_columns`、Step 3: 複数タグ CSR 結合バッファのデコード `point_columns_batch_from_buffers`、Step 5: `PointSummaryColumns`・`point_summary_columns_from_parts`・`point_summary_columns_from_value_parts`・`point_summary_columns_batch_from_buffers`・`concat_point_summary_columns`・`plan_time_windows` の `min_last_window`・`check_summary_window`・`check_monotonic_times`）はすべて実装済み。
