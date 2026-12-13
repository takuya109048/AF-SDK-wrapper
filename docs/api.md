# 公開 API

`afsdk_wrapper.adapters` の公開 API（AF SDK の読み込み、`PIClient`、`AFClient`、例外）の仕様。手順と例は [使い方ガイド](usage.md)、戻り値のデータ型は [データ型](data-types.md) を参照。

## AF SDK の読み込み

- 本番: `load_afsdk()` で pythonnet（`clr`）を読み込み、`clr.AddReference("OSIsoft.AFSDK")` を行う。アセンブリのフォルダーは環境変数 `AFSDK_ASSEMBLY_DIR` で指定でき、未指定なら .NET の既定の解決（GAC）に任せる
- オプションの C# ブリッジ DLL（[bridge/AfsdkWrapper.Bridge](../bridge/AfsdkWrapper.Bridge/README.md)）: 環境変数 `AFSDK_BRIDGE_DLL` に `AfsdkWrapper.Bridge.dll` のパスを指定すると、`load_afsdk()` 時に自動で読み込みを試みる（明示的に `load_bridge(dll_path)` でも可。状態確認は `is_bridge_loaded()`）。未指定・読み込み失敗時はエラーにせず既存の Python ループへフォールバックする
- pythonnet は extras（`pip install afsdk-wrapper[afsdk]`）で入れる任意の依存とする。pythonnet が入っていない、またはアセンブリを読み込めない場合は `AfsdkNotAvailableError`
- `PIClient` のモジュール（`afsdk_wrapper.adapters.client`）は import 時に `OSIsoft.AF` を読み込むため、本番では `load_afsdk()` の後に import する

```python
from afsdk_wrapper.adapters import load_afsdk

load_afsdk()

from afsdk_wrapper.adapters.client import PIClient

client = PIClient.connect("PIDA01")
values = client.recorded_values(["Plant.Flow", "Plant.Valve"], "*-1d", "*")
```

## `PIClient`

`PIClient.connect(server_name=None, page_size=1000, *, page_type=PageType.TAG_COUNT, operation_timeout=None)` で PI Data Archive に接続する（`None` は既定のサーバー）。

| メソッド | AF SDK の呼び出し | 戻り値 |
| --- | --- | --- |
| `find_points(name_filter, source_filter=None)` | `PIPoint.FindPIPoints` | `tuple[PointInfo, ...]` |
| `resolve_points(tags)` | `PIPoint.FindPIPoints` | `ResolvedPoints` |
| `current_value(tags)` | `PIPoint` / `PIPointList` の `CurrentValue` | 下記 |
| `recorded_value(tags, time, mode=RetrievalMode.AUTO)` | `PIPoint` / `PIPointList` の `RecordedValue` | 下記 |
| `recorded_values(tags, start, end, boundary=BoundaryType.INSIDE, max_count=0, *, filter_expression=None, include_filtered=False)` | `PIPoint` / `PIPointList` の `RecordedValues` | 下記 |
| `recorded_values_columns(tags, start, end, boundary=BoundaryType.INSIDE, max_count=0, *, window=None, chunk_max_count=None, filter_expression=None, include_filtered=False, max_concurrency=1)` | `PIPoint` / `PIPointList` の `RecordedValues` | `PointColumns` / `tuple[ColumnsResult, ...]` |
| `iter_recorded_values_columns(tags, start, end, boundary=BoundaryType.INSIDE, *, window=None, chunk_max_count=None, filter_expression=None, include_filtered=False, page_type=None, page_size=None, operation_timeout=None, max_concurrency=1)` | `PIPoint` / `PIPointList` の `RecordedValues`（遅延反復） | `Iterator[PointColumns]` / `Iterator[ColumnsResult]` |
| `recorded_values_by_count(tags, start, count, forward=True, boundary=BoundaryType.INSIDE, *, filter_expression=None, include_filtered=False)` | `PIPoint` / `PIPointList` の `RecordedValuesByCount` | 下記 |
| `recorded_values_by_count_columns(tags, start, count, forward=True, boundary=BoundaryType.INSIDE, *, chunk_max_count=None, filter_expression=None, include_filtered=False, max_concurrency=1)` | `PIPoint` / `PIPointList` の `RecordedValuesByCount` | `PointColumns` / `tuple[ColumnsResult, ...]` |
| `iter_recorded_values_by_count_columns(tags, start, count, forward=True, boundary=BoundaryType.INSIDE, *, chunk_max_count=None, filter_expression=None, include_filtered=False, page_type=None, page_size=None, operation_timeout=None, max_concurrency=1)` | `PIPoint` / `PIPointList` の `RecordedValuesByCount`（遅延反復） | `Iterator[PointColumns]` / `Iterator[ColumnsResult]` |
| `interpolated_value(tags, time)` | `PIPoint` / `PIPointList` の `InterpolatedValue` | 下記 |
| `interpolated_values(tags, start, end, interval, *, filter_expression=None, include_filtered=False)` | `InterpolatedValues` | 下記 |
| `interpolated_values_columns(tags, start, end, interval, *, window=None, filter_expression=None, include_filtered=False, max_concurrency=1)` | `InterpolatedValues` | `PointColumns` / `tuple[ColumnsResult, ...]` |
| `iter_interpolated_values_columns(tags, start, end, interval, *, window=None, filter_expression=None, include_filtered=False, page_type=None, page_size=None, operation_timeout=None, max_concurrency=1)` | `InterpolatedValues`（遅延反復） | `Iterator[PointColumns]` / `Iterator[ColumnsResult]` |
| `interpolated_values_by_count(tags, start, end, count, *, filter_expression=None, include_filtered=False)` | `InterpolatedValuesByCount` | 下記 |
| `interpolated_values_by_count_columns(tags, start, end, count, *, filter_expression=None, include_filtered=False, max_concurrency=1)` | `InterpolatedValuesByCount` | `PointColumns` / `tuple[ColumnsResult, ...]` |
| `iter_interpolated_values_by_count_columns(tags, start, end, count, *, filter_expression=None, include_filtered=False, page_type=None, page_size=None, operation_timeout=None, max_concurrency=1)` | `InterpolatedValuesByCount`（遅延反復） | `Iterator[PointColumns]` / `Iterator[ColumnsResult]` |
| `interpolated_values_at_times(tags, times, *, filter_expression=None, include_filtered=False)` | `InterpolatedValuesAtTimes` | 下記 |
| `interpolated_values_at_times_columns(tags, times, *, chunk_size=None, filter_expression=None, include_filtered=False, max_concurrency=1)` | `InterpolatedValuesAtTimes` | `PointColumns` / `tuple[ColumnsResult, ...]` |
| `iter_interpolated_values_at_times_columns(tags, times, *, chunk_size=None, filter_expression=None, include_filtered=False, page_type=None, page_size=None, operation_timeout=None, max_concurrency=1)` | `InterpolatedValuesAtTimes`（遅延反復） | `Iterator[PointColumns]` / `Iterator[ColumnsResult]` |
| `plot_values(tags, start, end, intervals)` | `PIPoint` / `PIPointList` の `PlotValues` | 下記 |
| `plot_values_columns(tags, start, end, intervals, *, max_concurrency=1)` | `PIPoint` / `PIPointList` の `PlotValues` | `PointColumns` / `tuple[ColumnsResult, ...]` |
| `iter_plot_values_columns(tags, start, end, intervals, *, page_type=None, page_size=None, operation_timeout=None, max_concurrency=1)` | `PIPoint` / `PIPointList` の `PlotValues`（遅延反復） | `Iterator[PointColumns]` / `Iterator[ColumnsResult]` |
| `summaries(tags, start, end, duration, summary_types, basis=CalculationBasis.TIME_WEIGHTED, timestamp=TimestampCalculation.AUTO)` | `Summaries` | 下記 |
| `summaries_columns(tags, start, end, duration, summary_types, basis=CalculationBasis.TIME_WEIGHTED, timestamp=TimestampCalculation.AUTO, *, window=None, max_concurrency=1)` | `Summaries` | `PointSummaryColumns` / `tuple[SummaryColumnsResult, ...]` |
| `iter_summaries_columns(tags, start, end, duration, summary_types, basis=CalculationBasis.TIME_WEIGHTED, timestamp=TimestampCalculation.AUTO, *, window=None, page_type=None, page_size=None, operation_timeout=None, max_concurrency=1)` | `Summaries`（遅延反復） | `Iterator[PointSummaryColumns]` / `Iterator[SummaryColumnsResult]` |
| `summary(tags, start, end, summary_types, basis=..., timestamp=...)` | `PIPoint` / `PIPointList` の `Summary` | 下記 |
| `summary_columns(tags, start, end, summary_types, basis=..., timestamp=..., *, max_concurrency=1)` | `PIPoint` / `PIPointList` の `Summary` | `PointSummaryColumns` / `tuple[SummaryColumnsResult, ...]` |
| `iter_summary_columns(tags, start, end, summary_types, basis=..., timestamp=..., *, page_type=None, page_size=None, operation_timeout=None, max_concurrency=1)` | `PIPoint` / `PIPointList` の `Summary`（遅延反復） | `Iterator[PointSummaryColumns]` / `Iterator[SummaryColumnsResult]` |

- `tags` にタグ名を 1 つ（`str`）渡した場合は、その PI Point の結果（`PointValue` / `PointValues` / `PointColumns` / `PointSummaries` / `PointSummaryColumns`）を返し、PI Point 単位の失敗は例外にする
- `tags` にタグ名の列（`list[str]` / `tuple[str, ...]`）または事前解決ハンドル `ResolvedPoints` を渡した場合は、`PIPointList` で一括取得し、要求した順の `tuple[ValueResult, ...]` / `tuple[ValuesResult, ...]` / `tuple[ColumnsResult, ...]` / `tuple[SummariesResult, ...]` / `tuple[SummaryColumnsResult, ...]` を返す。PI Point 単位の失敗は例外にせず `PointError` として返す
- サマリーの一括取得（`PIPointList.Summaries` / `PIPointList.Summary`）では、PI Point 単位のエラーは要求した各種別の結果になる。いずれかの種別がエラーならそのタグは 1 件の `PointError(kind=DATA_ERROR)` にする
- 一括取得のページング設定は `PIClient.connect(..., page_size=1000, page_type=PageType.TAG_COUNT, operation_timeout=None)` で指定する（`page_size`・`page_type`・`operation_timeout` プロパティで参照可）。`page_size`・`count`・`intervals` は正の整数、`operation_timeout` は正の `timedelta`（範囲外は `InvalidArgumentError`）。`PIPagingConfiguration` は呼び出しごとに新しく生成し、`operation_timeout` を指定した場合は `OperationTimeoutOverride` に設定する
- `plot_values` / `plot_values_columns` / `iter_plot_values_columns` は、`start`〜`end` を `intervals` 個の区間（代表的には描画ピクセル幅）に分けて各区間から最大 5 点（先頭・末尾・最大・最小・例外点最大 1 件）を PI Data Archive 側で抽出して返す。`iter_plot_values_columns` は他の `iter_*` と同様に遅延評価・到着順で返し、見つからなかったタグは反復の末尾で 1 回ずつ `PointError(kind=NOT_FOUND)` として返す
- `filter_expression` は AF SDK の `filterExpression`（Performance Equation の真偽の式。例: `"'Plant.Flow' > 50"`）にそのまま渡し、偽になった値を結果から除く。`include_filtered=True` なら、除いた区間の先頭に SYSTEM デジタルステート `Filtered` の Bad 値（`PIValue(value=DigitalState("Filtered", 244), quality=BAD)`）を入れる（`includeFilteredValues`）。式の解釈はラッパーでは行わない
  - 式の構文の誤りは PI Point 単位の失敗（`PIException`）として扱う: 単一のタグ名では `PointDataError`、一括取得では `PointError(kind=DATA_ERROR)`
  - 一括取得では、同じ式が各 PI Point に適用される

### 事前解決ハンドル（`ResolvedPoints`）

`client.resolve_points(tags)` でタグ名の列を一度だけ `PIPoint.FindPIPoints` で解決し、内部に `PIPointList` を保持する不変ハンドル `ResolvedPoints` を返す。同じタグ群に対して複数期間・複数メソッドを繰り返し呼ぶ際に、毎回のタグ検索と `PIPointList` 構築を省ける。

- プロパティ: `server_name: str`・`requested_tags: tuple[str, ...]`・`found_tags: tuple[str, ...]`（一意な解決済み正規タグ名）・`missing_tags: tuple[str, ...]`（見つからなかった一意なタグ名）
- `tags` に `str` 単体を渡すと `InvalidArgumentError`
- `PIClient` のすべての一括取得メソッドおよび遅延ストリーミングメソッドの `tags` にそのまま渡せる。別の PI Data Archive に接続した `PIClient` へ渡した場合は `InvalidArgumentError`

### 遅延ストリーミングとチャンク分割

莫大なデータ点数で OOM や PI Data Archive の `ArcMaxCollect` 上限超過を避けるため、遅延イテレータ API（`iter_*_columns`）と自動チャンク分割、およびオプション C# ブリッジ連携を提供する。複数の値を返す取得（記録値・件数指定の記録値・内挿値・件数指定の内挿値・指定時刻の内挿値・プロット値・サマリー）はすべて列指向版と `iter_*` を持つ。1 タグにつき 1 値を返す取得（`current_value` / `recorded_value` / `interpolated_value`）は、結果の件数がタグ数に比例するだけで 1 回の一括呼び出しで取得するため、列指向版・分割・並列の対象にしない。

- **遅延評価と到着順**: `iter_*_columns` は、呼び出し時に引数の検査と AF SDK への要求準備を即座に行い、AF SDK への要求送信と `PointColumns` / `PointSummaryColumns` への変換はイテレータの最初の `next()` 以降に 1 チャンク（または 1 タグ）ずつ実行する。一括取得では全件をメモリに溜めないため要求順への並べ替えは行わず、AF SDK の到着順に返す。見つからなかったタグは反復の末尾で 1 タグにつき 1 回 `PointError(kind=NOT_FOUND)` として返す。多窓・複数チャンクの一括取得で PI Point 単位のエラー（`PointError(kind=DATA_ERROR)`）が発生したタグは、最初の 1 回だけ `PointError` を返し、以降の窓・チャンクでは再取得・重複返却しない
- **空チャンクの扱い**: 分割オプション（`window` / `chunk_max_count` / `chunk_size`）を指定した場合は空チャンク（要素数 0 の `PointColumns` や全種別の列長が 0 の `PointSummaryColumns`）を yield しない。分割オプションをすべて省略した場合は 1 タグにつき 1 結果（0 件なら長さ 0）を yield する
- **ページング設定の呼び出し単位上書き**: `iter_*` では `page_type`・`page_size`・`operation_timeout` を個別に上書きできる（省略時は `PIClient` の設定を使用）
- **時間窓分割（`window: timedelta | None`）**: 期間を `window` 幅の連続区間に分割して順次取得し、窓境界で重複した同一時刻のイベントを自動で除去する（昇順・降順どちらも対応）
  - `recorded_values_columns` / `iter_recorded_values_columns`: `window` または `chunk_max_count` 指定時は `boundary=BoundaryType.INSIDE` に限り、`include_filtered=True` とは併用できない（連続して除かれた値の先頭だけを返すため、要求をまたぐと分割しない呼び出しと結果が変わる。条件外は `InvalidArgumentError`）。`recorded_values_columns` で `max_count > 0` と併用すると `InvalidArgumentError`
  - `interpolated_values_columns` / `iter_interpolated_values_columns`: 内挿グリッドのずれを防ぐため、`window` 指定時は `interval` を非ゼロの `timedelta` とし、`window` は `abs(interval)` の整数倍かつ時間の向きと一致する（正の `interval` は `start <= end`、負の `interval` は `start >= end`）ことを要求する。また `include_filtered=True` とは併用できない（条件外は `InvalidArgumentError`）
- **`maxCount` カーソルページング（`chunk_max_count: int | None`）**: `iter_recorded_values_columns` / `recorded_values_columns` で指定すると、1 回の要求上限を `chunk_max_count`（正の整数）に制限し、末尾タイムスタンプから重複なく継続取得して `ArcMaxCollect` を回避する（`window` と併用可、`include_filtered=True` とは併用不可）。一括取得で一部タグのみ上限に達した場合は、バルクストリームを最後まで読み切った後に該当タグだけ事前解決済み `PIPoint` で継続取得する。同一時刻のイベントが `chunk_max_count` 件以上連続して前進できない場合は `InvalidArgumentError`
- **サマリーの時間窓分割（`summaries_columns` / `iter_summaries_columns` の `window`）**: 区間の境界と窓の境界をそろえるため、`duration` を非ゼロの `timedelta` とし、`window` は `abs(duration)` の整数倍、時間の向きは `duration` の符号と一致させる（正の `duration` は `start <= end`、負の `duration` は `start >= end`。条件外は `InvalidArgumentError`）。区間は重ならないため、重複除去はせずに窓の順に結合する（`TimestampCalculation.AUTO` の `MINIMUM` / `MAXIMUM` は隣り合う区間で同じ時刻になりうる）。複数窓に分割した末尾の端数窓の幅が `abs(duration)` 未満で区間を 1 つも作れない場合は、その端数窓への要求を省く
  - イベント重み付け（`CalculationBasis.EVENT_WEIGHTED` と `EVENT_WEIGHTED_*`）は区間が 1 つだけの呼び出しで両端のイベントの扱いが変わるため、`window >= 2 * abs(duration)` を要求し、最後の窓が 2 区間未満になる場合は直前の窓に結合する
- **件数指定の記録値の分割（`recorded_values_by_count_columns` / `iter_recorded_values_by_count_columns` の `chunk_max_count`）**: 1 回の要求を `chunk_max_count` 件以下にし、前回末尾のタイムスタンプから `RecordedValuesByCount` を繰り返して合計 `count` 件まで取得する（境界の重複は除く）。`boundary=BoundaryType.INSIDE` に限り、`include_filtered=True` とは併用できない（`include_filtered` は連続して除かれた値の先頭だけを返すため、要求をまたぐと分割しない呼び出しと結果が変わる。条件外は `InvalidArgumentError`）。一括取得では最初のページを一括で取得し、件数が残るタグだけ事前解決済み `PIPoint` で続きを取得する。同じ時刻の値が `chunk_max_count` 件以上連続して前進できない場合は `InvalidArgumentError`
- **指定時刻の分割（`interpolated_values_at_times_columns` / `iter_interpolated_values_at_times_columns` の `chunk_size`）**: 時刻の列を `chunk_size` 件ずつに分けて要求する。AF SDK は単調でない時刻の列を拒むため、要求の前に列全体が単調（同じ時刻の連続は許す）であることを検査する（単調でなければ要求の前に `InvalidArgumentError`）。`include_filtered=True` とは併用できない
- **件数指定の内挿値（`interpolated_values_by_count_columns`）**: 時間の分割は提供しない。等間隔の時刻は AF SDK が範囲と件数から計算するため、部分範囲に分けた要求の時刻が分割しない要求と一致する保証がない（時間の分割が必要なら `interpolated_values_columns` の `window` を使う）
- **チャンク結合**: `iter_` の付かない列指向 API で `window` / `chunk_max_count` / `chunk_size` を指定すると、内部で分割取得した各チャンクを Rust で結合し、通常呼び出しと同じ `PointColumns` / `PointSummaryColumns`（単一タグ）または要求順の `tuple`（一括取得）として返す
- **有界並列取得と CSR 一括転送（`max_concurrency: int = 1`）**: 列指向 API では `max_concurrency`（`1..=64` の整数、範囲外は `InvalidArgumentError`）を指定できる。オプション C# ブリッジ DLL が読み込まれている場合、一括列指向取得では `BatchColumnReader` による CSR 複数タグ一括転送（サマリーは種別ごとのエントリー）が透過的に有効になり、さらに `max_concurrency > 1` では .NET 側の有界並列ワーカーと有界キュー（`ParallelBatchFetcher`）でタグバケット・時間窓（指定時刻は時刻のチャンク）を並列取得する（時間窓順・境界重複除去・`chunk_max_count` カーソル継続は直列時と完全に一致する）。ブリッジ DLL 未導入、または該当するメソッドの並列取得がない旧版の DLL では、そのメソッドだけ直列経路へ透過的にフォールバックする

### 時刻と間隔の指定

- 時刻（`start` / `end` / `times`）: タイムゾーン付きの `datetime`、または PI 時刻文字列（`"*-1d"`、`"T+8h"` など）。文字列の解釈は AF SDK（`AFTime` / `AFTimeRange`）に任せる
  - `start` と `end` が両方とも文字列の場合は `AFTimeRange(start, end)` で作り、相対指定の規則（一方の端からの相対）を AF SDK に適用させる
  - タイムゾーンのない `datetime` は受け付けない（`InvalidArgumentError`）
  - `interpolated_values_at_times` / `interpolated_values_at_times_columns` / `iter_interpolated_values_at_times_columns` の `times` に単独の `str` / `bytes` を渡すと `InvalidArgumentError`（1 文字ずつ時刻として解釈しない）。また、列全体が単調でない場合も要求前に `InvalidArgumentError`
- 間隔（`interval` / `duration`）: `timedelta`（UTC で等間隔）、または AF SDK の間隔文字列（`"1h"`、`"1d"` など。`d` 以上は現地時刻の暦）。ゼロ間隔は `InvalidArgumentError`

## `AFClient`

`AFClient.connect(system_name=None, database_name=None)` で AF データベースに接続する（`None` は既定の PI System・既定の AF データベース）。PI System が見つからなければ `ServerNotFoundError`、AF データベースが見つからなければ `DatabaseNotFoundError`。

| メソッド | AF SDK の呼び出し | 戻り値 |
| --- | --- | --- |
| `elements(parent_path="")` | `AFDatabase.Elements` / `AFElement.Elements` | 子要素の `tuple[ElementInfo, ...]`（`""` は AF データベース直下） |
| `element(path)` | `AFElements[パス]` | `ElementInfo` |
| `attributes(path)` | `AFElement.Attributes` / `AFAttribute.Attributes` | 要素の属性、または属性の子属性の `tuple[AttributeInfo, ...]` |
| `attribute(path)` | `AFAttributes[パス]` | `AttributeInfo` |
| `attribute_value(path)` | `AFAttribute.GetValue()` | `AttributeValue`（PI Point データ参照ではスナップショット） |

- パスは AF データベースからの相対パスで指定する。要素は `\` で区切り（`Area1\Pump01`）、属性は要素のパスに `|` で続ける（`Area1\Pump01|Flow|High Limit`）。`attributes(path)` は `|` を含めば属性の子属性、含まなければ要素の属性を返す。不正なパス（空、空の名前、先頭が `\`・`.`・`|` など）は `InvalidArgumentError`
- 結果の `path` は AF SDK の `GetPath()` の完全なパス（`\\PI System\データベース\…`）
- 要素・属性が見つからなければ `AssetNotFoundError`。属性の PI Point を解決できなければ `PointDataError`
- `AttributeInfo.pi_point` は `AFAttribute.PIPoint` のタグ名。そのため PI Point データ参照の属性を一覧するときにも PI Point の解決が行われる

## 例外

すべて `AfsdkWrapperError` の派生とし、AF SDK・.NET の例外は境界で変換する。

| 例外 | 条件 |
| --- | --- |
| `AfsdkNotAvailableError` | AF SDK を読み込めない |
| `ServerNotFoundError` | 指定した PI Data Archive がない、または既定のサーバーがない |
| `PointNotFoundError` | 単一のタグ名の呼び出しで PI Point が存在しない |
| `DatabaseNotFoundError` | 指定した AF データベースがない、または既定の AF データベースがない |
| `AssetNotFoundError` | `AFClient` で指定したパスの要素・属性がない |
| `PointDataError` | 単一のタグ名の呼び出しで PI Data Archive がエラーを返した（`PIException`）、または一括取得全体が失敗した |
| `InvalidArgumentError` | 引数の不正（AF SDK・.NET の `ArgumentException` 系・`FormatException`・`OverflowException`、タイムゾーンのない `datetime`、チャンク分割時のカーソル進行停滞など） |

- 一括取得で PI Data Archive 全体のエラー（`PIException`、`AggregateException`、または `OperationCanceledException` と `PIPagingConfiguration.Error` に格納された例外・`AggregateException`）が送出された場合も `PointDataError` にする（内部例外がすべて `ArgumentException` / `FormatException` / `OverflowException` の場合は `InvalidArgumentError`）
