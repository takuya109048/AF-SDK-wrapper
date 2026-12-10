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

`PIClient.connect(server_name=None)` で PI Data Archive に接続する（`None` は既定のサーバー）。

| メソッド | AF SDK の呼び出し | 戻り値 |
| --- | --- | --- |
| `find_points(name_filter, source_filter=None)` | `PIPoint.FindPIPoints` | `tuple[PointInfo, ...]` |
| `current_value(tags)` | `PIPoint` / `PIPointList` の `CurrentValue` | 下記 |
| `recorded_value(tags, time, mode=RetrievalMode.AUTO)` | `PIPoint` / `PIPointList` の `RecordedValue` | 下記 |
| `recorded_values(tags, start, end, boundary=BoundaryType.INSIDE, max_count=0, *, filter_expression=None, include_filtered=False)` | `PIPoint` / `PIPointList` の `RecordedValues` | 下記 |
| `recorded_values_columns(tags, start, end, boundary=BoundaryType.INSIDE, max_count=0, *, filter_expression=None, include_filtered=False)` | `PIPoint` / `PIPointList` の `RecordedValues` | `PointColumns` / `tuple[ColumnsResult, ...]` |
| `recorded_values_by_count(tags, start, count, forward=True, boundary=BoundaryType.INSIDE, *, filter_expression=None, include_filtered=False)` | `PIPoint` / `PIPointList` の `RecordedValuesByCount` | 下記 |
| `interpolated_value(tags, time)` | `PIPoint` / `PIPointList` の `InterpolatedValue` | 下記 |
| `interpolated_values(tags, start, end, interval, *, filter_expression=None, include_filtered=False)` | `InterpolatedValues` | 下記 |
| `interpolated_values_columns(tags, start, end, interval, *, filter_expression=None, include_filtered=False)` | `InterpolatedValues` | `PointColumns` / `tuple[ColumnsResult, ...]` |
| `interpolated_values_by_count(tags, start, end, count, *, filter_expression=None, include_filtered=False)` | `InterpolatedValuesByCount` | 下記 |
| `interpolated_values_at_times(tags, times, *, filter_expression=None, include_filtered=False)` | `InterpolatedValuesAtTimes` | 下記 |
| `summaries(tags, start, end, duration, summary_types, basis=CalculationBasis.TIME_WEIGHTED, timestamp=TimestampCalculation.AUTO)` | `Summaries` | 下記 |
| `summary(tags, start, end, summary_types, basis=..., timestamp=...)` | `PIPoint.Summary` | 下記 |

- `tags` にタグ名を 1 つ（`str`）渡した場合は、その PI Point の結果（`PointValue` / `PointValues` / `PointColumns` / `PointSummaries`）を返し、PI Point 単位の失敗は例外にする
- `tags` にタグ名の列を渡した場合は、`PIPointList` で一括取得し、要求した順の `tuple[ValueResult, ...]` / `tuple[ValuesResult, ...]` / `tuple[ColumnsResult, ...]` / `tuple[SummariesResult, ...]` を返す。PI Point 単位の失敗は例外にせず `PointError` として返す
- `summary` の一括版は、疑似 AF SDK の対象範囲に `PIPointList.Summary` がないため、PI Point ごとに `PIPoint.Summary` を呼んで同じ形に揃える（リファレンスと異なる実装）
- 一括取得のページング設定は `PIClient.connect(..., page_size=1000)` で指定する（`PIPageType.TagCount`）。`page_size` と `count` は正の整数（0 以下は `InvalidArgumentError`）
- `filter_expression` は AF SDK の `filterExpression`（Performance Equation の真偽の式。例: `"'Plant.Flow' > 50"`）にそのまま渡し、偽になった値を結果から除く。`include_filtered=True` なら、除いた区間の先頭に SYSTEM デジタルステート `Filtered` の Bad 値（`PIValue(value=DigitalState("Filtered", 244), quality=BAD)`）を入れる（`includeFilteredValues`）。式の解釈はラッパーでは行わない
  - 式の構文の誤りは PI Point 単位の失敗（`PIException`）として扱う: 単一のタグ名では `PointDataError`、一括取得では `PointError(kind=DATA_ERROR)`
  - 一括取得では、同じ式が各 PI Point に適用される

### 時刻と間隔の指定

- 時刻（`start` / `end` / `times`）: タイムゾーン付きの `datetime`、または PI 時刻文字列（`"*-1d"`、`"T+8h"` など）。文字列の解釈は AF SDK（`AFTime` / `AFTimeRange`）に任せる
  - `start` と `end` が両方とも文字列の場合は `AFTimeRange(start, end)` で作り、相対指定の規則（一方の端からの相対）を AF SDK に適用させる
  - タイムゾーンのない `datetime` は受け付けない（`InvalidArgumentError`）
- 間隔（`interval` / `duration`）: `timedelta`（UTC で等間隔）、または AF SDK の間隔文字列（`"1h"`、`"1d"` など。`d` 以上は現地時刻の暦）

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
| `PointDataError` | 単一のタグ名の呼び出しで PI Data Archive がエラーを返した（`PIException`） |
| `InvalidArgumentError` | 引数の不正（AF SDK の `ArgumentException` 系・`FormatException`、タイムゾーンのない `datetime` など） |

- 一括取得で PI Data Archive 全体のエラー（`PIException`）が送出された場合も `PointDataError` にする
