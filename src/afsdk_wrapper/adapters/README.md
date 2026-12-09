# adapters（AF SDK との連携）

AF SDK を呼び出し、結果を [core](../core/README.md) のデータ型に変換する薄い I/O 層。

## 方針

- AF SDK の API は `OSIsoft.AF.*` から import して直接呼び出す。本物（pythonnet 経由）と [疑似 AF SDK](../../../fakes/afsdk/README.md) で import 文と呼び出しコードを同一にする
- .NET の型と Python の型の差（[疑似 AF SDK の「本物との差異」](../../../fakes/afsdk/README.md)）は、両方を受け付ける変換関数に閉じ込める
- adapters には AF SDK（.NET）・pythonnet に触れる処理だけを置く。.NET に触れない処理（時刻の変換・丸め、列挙の対応表、フラグの合成、パス・引数の検査、結果の組み立て、並べ替えなど）は core（Rust 実装）に置く（Rust 優先。移行の状況は [core の README の「Rust 移行」](../core/README.md#rust-移行)）
- 対象の機能は疑似 AF SDK の対象範囲（PI タグ検索・生データ・内挿値・サマリー・一括取得の読み取り、AF の階層と属性の現在値の読み取り）に限る

## AF SDK の読み込み

- 本番: `load_afsdk()` で pythonnet（`clr`）を読み込み、`clr.AddReference("OSIsoft.AFSDK")` を行う。アセンブリのフォルダーは環境変数 `AFSDK_ASSEMBLY_DIR` で指定でき、未指定なら .NET の既定の解決（GAC）に任せる
- オプションの C# ブリッジ DLL（[bridge/AfsdkWrapper.Bridge](../../../bridge/AfsdkWrapper.Bridge/README.md)）: 環境変数 `AFSDK_BRIDGE_DLL` に `AfsdkWrapper.Bridge.dll` のパスを指定すると、`load_afsdk()` 時に自動で読み込みを試みる（明示的に `load_bridge(dll_path)` でも可。状態確認は `is_bridge_loaded()`）。未指定・読み込み失敗時はエラーにせず既存の Python ループへフォールバックする
- 開発・テスト: `load_afsdk()` は呼ばず、疑似 AF SDK を import パスに追加する（pytest は `pyproject.toml` の設定で追加済み）
- pythonnet は extras（`pip install afsdk-wrapper[afsdk]`）で入れる任意の依存とする。pythonnet が入っていない、またはアセンブリを読み込めない場合は `AfsdkNotAvailableError`
- `PIClient` のモジュール（`afsdk_wrapper.adapters.client`）は import 時に `OSIsoft.AF` を読み込むため、本番では `load_afsdk()` の後に import する

```python
from afsdk_wrapper.adapters import load_afsdk

load_afsdk()

from afsdk_wrapper.adapters.client import PIClient

client = PIClient.connect("PIDA01")
values = client.recorded_values(["Plant.Flow", "Plant.Valve"], "*-1d", "*")
```

## 公開 API: `PIClient`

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
- `tags` にタグ名の列を渡した場合は、`PIPointList` で一括取得し、要求した順の `tuple[ValueResult, ...]` / `tuple[ValuesResult, ...]` / `tuple[ColumnsResult, ...]` / `tuple[SummariesResult, ...]` を返す（並べ替えは core の `order_results`）。PI Point 単位の失敗は例外にせず `PointError` として返す
- `summary` の一括版は、疑似 AF SDK の対象範囲に `PIPointList.Summary` がないため、PI Point ごとに `PIPoint.Summary` を呼んで同じ形に揃える（リファレンスと異なる実装）
- 一括取得のページング設定は `PIClient.connect(..., page_size=1000)` で指定する（`PIPageType.TagCount`）。`page_size` と `count` の検査（正の整数）は core の `check_positive`（Rust）で行う
- `filter_expression` は AF SDK の `filterExpression`（Performance Equation の真偽の式。例: `"'Plant.Flow' > 50"`）にそのまま渡し、偽になった値を結果から除く。`include_filtered=True` なら、除いた区間の先頭に SYSTEM デジタルステート `Filtered` の Bad 値（`PIValue(value=DigitalState("Filtered", 244), quality=BAD)`）を入れる（`includeFilteredValues`）。式の解釈はラッパーでは行わない
  - 式の構文の誤りは PI Point 単位の失敗（`PIException`）として扱う: 単一のタグ名では `PointDataError`、一括取得では `PointError(kind=DATA_ERROR)`
  - 一括取得では、同じ式が各 PI Point に適用される

### 時刻と間隔の指定

- 時刻（`start` / `end` / `times`）: タイムゾーン付きの `datetime`、または PI 時刻文字列（`"*-1d"`、`"T+8h"` など）。文字列の解釈は AF SDK（`AFTime` / `AFTimeRange`）に任せる
  - `start` と `end` が両方とも文字列の場合は `AFTimeRange(start, end)` で作り、相対指定の規則（一方の端からの相対）を AF SDK に適用させる
  - タイムゾーンのない `datetime` は受け付けない（`InvalidArgumentError`）
- 間隔（`interval` / `duration`）: `timedelta`（UTC で等間隔）、または AF SDK の間隔文字列（`"1h"`、`"1d"` など。`d` 以上は現地時刻の暦）

## 公開 API: `AFClient`

`AFClient.connect(system_name=None, database_name=None)` で AF データベースに接続する（`None` は既定の PI System・既定の AF データベース）。PI System が見つからなければ `ServerNotFoundError`、AF データベースが見つからなければ `DatabaseNotFoundError`。

| メソッド | AF SDK の呼び出し | 戻り値 |
| --- | --- | --- |
| `elements(parent_path="")` | `AFDatabase.Elements` / `AFElement.Elements` | 子要素の `tuple[ElementInfo, ...]`（`""` は AF データベース直下） |
| `element(path)` | `AFElements[パス]` | `ElementInfo` |
| `attributes(path)` | `AFElement.Attributes` / `AFAttribute.Attributes` | 要素の属性、または属性の子属性の `tuple[AttributeInfo, ...]` |
| `attribute(path)` | `AFAttributes[パス]` | `AttributeInfo` |
| `attribute_value(path)` | `AFAttribute.GetValue()` | `AttributeValue`（PI Point データ参照ではスナップショット） |

- パスは AF データベースからの相対パスで指定する。要素は `\` で区切り（`Area1\Pump01`）、属性は要素のパスに `|` で続ける（`Area1\Pump01|Flow|High Limit`）。`attributes(path)` は `|` を含めば属性の子属性、含まなければ要素の属性を返す。パスの検査と分割は core の `parse_element_path` / `parse_attribute_path` / `parse_asset_path`（Rust）で行う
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

- .NET の例外は本物・疑似とも `System` 名前空間から import して捕捉する（疑似 AF SDK の `System` 名前空間は例外クラスのみ）
- 一括取得で PI Data Archive 全体のエラー（`PIException`）が送出された場合も `PointDataError` にする

## 変換関数

| 変換 | 内容 |
| --- | --- |
| `AFValue` → `PIValue` | adapters は `Timestamp.UtcSeconds`（本物・疑似とも `float`）、`Value`（`AFEnumerationValue` は `DigitalState` に変換）、`Status` のビット値を取り出し、core の `pi_value_from_parts` / `pi_values_from_parts` / `point_values_from_parts`（Rust）で `PIValue`・`PointValues` を作る（時刻はマイクロ秒に丸める）。`DateTime` を介さないのは、pythonnet 3 では .NET の `DateTime` が Python の `datetime` に自動変換されないため。値の数だけ .NET を呼び出すため、`Timestamp` などのプロパティの参照は 1 値につき 1 回にし、連続して同じ `Status` オブジェクト（`is` で同一）が返る場合は `Convert.ToInt32` の再呼び出しを省く |
| `AFValues` → `PointColumns` | `convert.to_point_columns` は、オプションの C# ブリッジ DLL が読み込まれていれば `ColumnExtractor.ExtractColumns` を 1 回呼んで `core.point_columns_from_buffers`（Rust）で組み立てる。未導入時は `Timestamp.UtcSeconds`・数値（非数値は `None` として `DigitalState` 生成を省く）・`Status` のビット値を取り出し、core の `point_columns_from_parts`（Rust）で列指向の `PointColumns` を作る |
| エラーを包んだ `AFValue` / `AFValues` → `PointError` | 一括取得で `Status=Bad` かつ `Value` が例外の `AFValue`（またはその 1 件だけの `AFValues`）を `PointError(kind=DATA_ERROR)` にする |
| `PIPoint` → `PointInfo` | `Name`, `PointType`, `Step`。`PointType` は `System.Convert.ToInt32` で取り出した値を core の `point_type_from_af_value`（Rust）で変換する |
| core の列挙型 ↔ AF SDK の列挙型 | 値の対応は core（Rust）の `*_af_value` / `*_from_af_value` で求め、AF SDK の列挙型は値から列挙型のコンストラクター（`AFBoundaryType(値)` など）で作る。`SummaryType` の集合は `summary_types_af_value` で `AFSummaryTypes` のフラグの値に合成する。サマリーの結果のキー（`AFSummaryTypes`）は `summary_type_from_af_value` で `SummaryType` にする |
| `datetime` → `AFTime` | core の `utc_seconds`（Rust）で求めた UTC の 1970-01-01 からの秒数（`float`）を `AFTime(Double)` に渡す（`AFTime(DateTime)` は pythonnet の型変換に依存するため使わない） |
| `timedelta` → `AFTimeSpan` | `AFTimeSpan(0, 0, 0, 0, 0, 秒数, 0)`。秒数は core の `interval_seconds`（Rust）で求める（`AFTimeSpan(TimeSpan)` は `System.TimeSpan` が必要なため使わない） |
| サマリーの結果（`IDictionary<AFSummaryTypes, AFValues>` / `<AFSummaryTypes, AFValue>`）→ `PointSummaries` | `KeyValuePair` を反復してキーの値（`System.Convert.ToInt32`）と `PIValue` のタプルを取り出し、core の `point_summaries_from_parts`（Rust）で組み立てる |
| `AFValue.Value` のうち上記以外の型 | `Timestamp` 型の PI Point の値など、core の `PIValueData` にない型は `str()` で文字列にする |

## pythonnet の挙動の前提

本物の AF SDK で確認する手段はないため、pythonnet の挙動は文書（pythonnet リポジトリの `CHANGELOG.md` と `doc/source/python.rst`）で確認できたものだけに依存する。疑似 AF SDK は、以下の確認できない挙動を adapters が使った場合にエラーにする。

| 使う挙動 | 根拠 |
| --- | --- |
| ジェネリック型を `List[String]()` のように型を指定して作る | python.rst（Generic types support the subscript syntax） |
| `IEnumerable` / `IEnumerable<T>` を Python の `for` で反復する | python.rst（Managed arrays and managed objects that implement the IEnumerable ... can be iterated over） |
| 列挙型を値から `AFSummaryTypes(ビット値)`・`AFBoundaryType(値)` のようにコンストラクターで作る | CHANGELOG 3.0.0（use enum members or enum constructor） |
| 静的メソッド（`System.Convert.ToInt32`）を呼ぶ | python.rst（Static methods may be called ... through the class） |
| インデクサー（`PIServers()[name]`、`AFElements[path]` など）を `[]` で呼ぶ | python.rst（Using Indexers: one can call the indexer using standard Python indexing syntax） |
| .NET の例外を `except` で捕捉する | python.rst（Managed exceptions can be raised and caught in the same way as ordinary Python exceptions） |

| 使わない挙動（文書で確認できない） | 代わりの方法 |
| --- | --- |
| Python の `list` を `IList<T>` / `IEnumerable<T>` の引数に渡す | `convert.to_string_list` / `convert.to_af_time_list` で `List[String]` / `List[AFTime]` を作る。`PIPointList` は空で作って `Add` で 1 件ずつ追加する |
| `int()` で列挙型の値を取り出す（3.0.0 で暗黙の変換は廃止） | `convert.enum_value`（`System.Convert.ToInt32(Object)`） |
| 列挙型のフラグを `\|` で合成する | `int` のビット和を求め、`AFSummaryTypes(ビット値)` で作る |
| `IDictionary` を Python の `dict` として扱う（3.0.0 で .NET のコレクションは Python のコレクションに自動変換されなくなった） | 反復して `KeyValuePair` の `Key` / `Value` を読む |
| `len()` で .NET のコレクションの件数を取る | `Count` プロパティを使う |
| `System.DateTime` と Python の `datetime` の相互変換 | `AFTime.UtcSeconds` と `AFTime(Double)` を使う（上記「変換関数」） |

- 一括取得でエラーを包んだ値の判定は、`AFValue.Value` が `System.Exception` のインスタンスかを `isinstance` で調べる。.NET のオブジェクトに対する `isinstance` は文書に明記されていないが、例外を `except`（Python の例外の型の判定）で捕捉できることからの推論として採用する
