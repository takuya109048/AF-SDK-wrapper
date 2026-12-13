# 疑似 AF SDK

本物の AF SDK（`OSIsoft.AFSDK.dll`）が存在しない開発・CI 環境で、ラッパーの開発とテストを行うための疑似実装。

## 目的と基本方針

- ラッパーの adapters が使用する AF SDK の API を、[リファレンス](https://docs.aveva.com/bundle/af-sdk/page/html/af-sdk-overview.htm)に基づいて Python で再現する
- 本物と同じ名前空間・クラス名・メソッド名・引数順で実装し、adapters の import 文と呼び出しコードを本物と完全に同一にする
  - 本番: pythonnet 経由で本物の `OSIsoft.AF.*` を読み込む
  - 開発・テスト: 本ディレクトリを import パスに追加し、疑似の `OSIsoft.AF.*` を読み込む
- 再現範囲はラッパーが使用する機能に限定し、範囲外の API は実装しない（呼び出された場合は `AttributeError` などで明示的に失敗する）
- 疑似 PI Server のデータ（PI Point・記録値・現在時刻）はテスト側から投入する。結果を決定的にするため、サーバーの現在時刻も固定値で注入できるようにする
- データ投入用の API は本物に存在しないため、`OSIsoft` 名前空間とは別のパッケージに置き、本物の名前空間を汚さない

## 構成

| パス | 内容 |
| --- | --- |
| `OSIsoft/AF/{Time,Data,Asset,PI}/` | 本物と同じ名前空間の疑似クラス。公開名は本物に存在するものだけにする |
| `System/` | .NET の `System` 名前空間の疑似（例外クラス、`String`、`TimeSpan`、`Convert`、`System.Collections.Generic` の `List` / `Dictionary` / `KeyValuePair`。実体は `afsdk_fake.exceptions`・`afsdk_fake.net`） |
| `afsdk_fake/` | 疑似専用の API（実行環境の設定、データ投入、例外クラス）と内部実装 |

- テストでは `pyproject.toml` の pytest 設定で本ディレクトリを import パスに追加する

### 本物との差異（adapters で吸収する）

- .NET の基本型は Python の型で返す。adapters に、.NET 型と Python 型の両方を受け付ける変換関数を設け、差異をそこに閉じ込める

| .NET の型 | 疑似での型 |
| --- | --- |
| `System.DateTime` | タイムゾーン付きの `datetime` |
| `System.TimeSpan` | 戻り値（`AFTimeRange.Span` 等）は `timedelta`。引数（`PIPagingConfiguration` 等）は疑似の `System.TimeSpan`（`FromSeconds` / `FromMilliseconds`。範囲は .NET 準拠の約 ±10,675,199 日で、範囲外・無限大は `OverflowException`） |
| `System.Double` / `Int32` / `String` / `Boolean` | `float` / `int` / `str` / `bool` |
| `IList<T>` / `IEnumerable<T>`（戻り値） | `FindPIPoints` 等は疑似の `System.Collections.Generic.List`（`list` の派生）。`PIPointList` の複数値一括取得は遅延評価・1 回限り反復可能な疑似 `IEnumerable`（`afsdk_fake.net.OneShotEnumerable`） |
| `IList<T>` / `IEnumerable<T>`（引数） | 疑似の `List`、`AFValues`、`PIPointList` などの .NET の型に限る（下記） |
| `IDictionary<K, V>` | 疑似の `System.Collections.Generic.Dictionary`（反復すると .NET と同じく `KeyValuePair` を返す） |

- `System` 名前空間の例外は、.NET の例外名と同じ名前のクラスを `afsdk_fake.exceptions` に定義して送出する（`FormatException`、`ArgumentOutOfRangeException`、`ArgumentNullException`、`OverflowException`、`InvalidOperationException`、`OperationCanceledException`、`AggregateException` など）。adapters が本物と同じ `from System import ArgumentException` で捕捉できるよう、疑似の `System` 名前空間からも同じクラスを公開する。AF SDK 自身の例外（`PIException` など）は本物と同じ名前空間に置く
- .NET の例外はすべて `System.Exception` に相当する基底クラス（`afsdk_fake.exceptions.NetException`。疑似の `System` 名前空間では `Exception` として公開）を継承する
- .NET のコレクションを受け取る引数（`FindPIPoints` の名前リストと `attributeNames`、`InterpolatedValuesAtTimes` の時刻リスト、`PIPointList` のコンストラクターと `AddRange`）に Python の `list`・`tuple`・`set`・イテレーターを渡すと `FakeNotSupportedError` を送出する。pythonnet 3 がこれらを .NET のコレクションに変換するかは文書で確認できないため、adapters が `List[String]()` などで .NET の型を明示的に作ることを疑似で強制する
- `PIPagingConfiguration` の `TimeSpan` 引数（`OperationTimeoutOverride`・`KeepAliveTimeout`）に Python の `timedelta` を渡すと `FakeNotSupportedError` を送出する。adapters が `System.TimeSpan.FromSeconds(...)` で明示的に作ることを疑似で強制する
- `System.Convert.ToInt32` は疑似の列挙型（`IntEnum` / `IntFlag`）と `int`、`System.Convert.ToDouble` は `bool`・`int`・`float`・`decimal.Decimal` を受け付ける
- .NET のオーバーロードは、1 つのメソッドで引数の型により分岐して再現する。型だけでは区別できないもの（`AFTime(Int64 ticks)` と `AFTime(Double seconds)` など）は、範囲外として明示的にエラーにする
- 時刻の精度はマイクロ秒（.NET は 100 ナノ秒）
- 列挙型のメンバー名が Python の予約語と重なる場合（`AFSummaryTypes.None`）は、本物の pythonnet と同様に `getattr(AFSummaryTypes, "None")` で参照する

### 実行環境（現在時刻・タイムゾーン）

- 本物では `*` や `Today` はクライアントの時計とタイムゾーンで解釈される。疑似ではこれを `afsdk_fake` の実行環境として注入する
- 実行環境はプロセス全体で共有する（本物のシステム時計に相当するため）。テストごとに設定し、終了時に既定値（現在時刻は固定値、タイムゾーンは UTC）へ戻す

### データ投入

- `afsdk_fake.server.register_server(name, points=(), default=False, *, arc_max_collect=None, bulk_error=None, on_point_read=None)` で疑似 PI Server を登録する。`PIServers()` は登録済みのサーバーを返し、`DefaultPIServer` は `default=True` で登録したサーバー（なければ最初に登録したサーバー）
- `arc_max_collect` に正の整数を指定すると、PI Data Archive の `ArcMaxCollect` 上限を模擬する。`RecordedValues` / `RecordedValuesByCount` / `InterpolatedValues` / `InterpolatedValuesByCount` / `InterpolatedValuesAtTimes` / `PlotValues` で返却件数が上限を超えた場合、`PIException("[-11091] Event collection exceeded the maximum allowed.")` を送出する（一括取得では対象 PI Point の Bad 値に包む）。`RecordedValues` で `maxCount` を `arc_max_collect` 以下に指定した場合は上限内に収まるため成功する
- `bulk_error` にエラー文字列（`PIException` として扱う）または .NET 例外（`PIException`・`AggregateException` 等）を指定すると、空でない `PIPointList` の複数値一括取得の反復開始時に `pagingConfig.Error` へその例外を格納して `OperationCanceledException` を送出する
- `on_point_read` にコールバック（`Callable[[str], None]`）を指定すると、PI Point のアーカイブ読み出しごとにタグ名で呼び出す（一括取得の遅延評価をテストで検証するために使う）
- PI Point は `afsdk_fake.server.FakePoint`（名前、`PIPointType`、Step、Point Source、記録値の列）で定義する。記録値は `afsdk_fake.server.FakeEvent`（時刻、値、`AFValueStatus`）で、時刻順に並べる必要はない
- SYSTEM デジタルステートの記録値は `FakeEvent.system_state(時刻, "No Data")` で作成し、状態は `Bad` とする
- PI Point 単位のエラーを再現する場合は `FakePoint` の `error` にメッセージを指定する。その PI Point のデータ取得は `PIException` を送出する（一括取得では、その PI Point の結果がエラーを包んだ Bad 値になる）
- `afsdk_fake.server.reset_servers()` で登録をすべて消す。テストごとに実行環境とあわせて初期化する
- AF の階層は `afsdk_fake.assets.register_pi_system(name, databases, default=False)` で登録する。`PISystems().DefaultPISystem` は `default=True` で登録した PI System（なければ最初に登録した PI System）、`DefaultDatabase` は `default=True` の AF データベース（なければ最初の AF データベース）。AF データベースは `FakeDatabase`（名前、要素の列、説明、`default`）、要素は `FakeElement`（名前、属性の列、子要素の列、説明）、属性は `FakeAttribute`（名前、静的な値または PI Point 参照、子属性の列、説明）で定義する。名前は空にできず、パスの区切り（`\` と `|`）を含められない。同じコレクションの中で名前は大文字・小文字を区別せず一意にする
- PI Point データ参照の属性は `FakeAttribute(name, pi_point=PIPointReference(サーバー名, タグ名))` で定義し、PI Point は `register_server` で登録した疑似 PI Server から解決する。`afsdk_fake.assets.reset_pi_systems()` で登録をすべて消す
- 範囲外の引数（`filterExpression` で対応外の構文を使うなど）は `afsdk_fake.exceptions.FakeNotSupportedError` を送出する

## 対象範囲

- 対象: PI Data Archive（PI Server・PI Point・時系列データ）の読み取り、AF の階層（PI System・AF データベース・要素・属性）の読み取りと属性の現在値
- 対象外: データの書き込み、非同期版メソッド（`*Async`）、要素テンプレート・カテゴリ・イベントフレーム、属性の時系列データ（`AFAttribute.Data`）、PI Point 以外のデータ参照（数式・テーブル参照など）

### 名前空間と主なクラス

| 名前空間 | クラス・列挙型 |
| --- | --- |
| `OSIsoft.AF` | `AFListResults`, `PISystems`, `PISystem`, `AFDatabases`, `AFDatabase` |
| `OSIsoft.AF.PI` | `PIServers`, `PIServer`, `PIPoint`, `PIPointList`, `PIPointType`, `PIPagingConfiguration`, `PIPageType`, `PIException` |
| `OSIsoft.AF.Data` | `AFSummaryTypes`, `AFCalculationBasis`, `AFTimestampCalculation`, `AFBoundaryType`, `AFRetrievalMode` |
| `OSIsoft.AF.Asset` | `AFValue`, `AFValues`, `AFValueStatus`, `AFEnumerationValue`, `AFElements`, `AFElement`, `AFAttributes`, `AFAttribute` |
| `OSIsoft.AF.Time` | `AFTime`, `AFTimeRange`, `AFTimeSpan` |

### 機能と再現する API

| 機能 | API | リファレンス |
| --- | --- | --- |
| PI System 取得 | `PISystems().DefaultPISystem`、`PISystems()[name]`、`PISystem.Connect()` | [PISystems](https://docs.aveva.com/bundle/af-sdk/page/html/T_OSIsoft_AF_PISystems.htm) |
| AF データベース取得 | `PISystem.Databases` → `AFDatabases`（`DefaultDatabase`、`[name]`） | [AFDatabases](https://docs.aveva.com/bundle/af-sdk/page/html/T_OSIsoft_AF_AFDatabases.htm) |
| 要素の階層 | `AFDatabase.Elements` / `AFElement.Elements` → `AFElements`（`[name]`、`[相対パス]`）。`AFElement` の `Name`、`Description`、`Elements`、`Attributes`、`Parent`、`Database`、`HasChildren`、`GetPath()` | [AFElement](https://docs.aveva.com/bundle/af-sdk/page/html/T_OSIsoft_AF_Asset_AFElement.htm) |
| 属性 | `AFElement.Attributes` / `AFAttribute.Attributes` → `AFAttributes`（`[name]`、`[相対パス]`）。`AFAttribute` の `Name`、`Description`、`Element`、`Parent`、`Attributes`、`HasChildren`、`PIPoint`、`GetPath()`、`GetValue()` | [AFAttribute](https://docs.aveva.com/bundle/af-sdk/page/html/T_OSIsoft_AF_Asset_AFAttribute.htm) |
| サーバー取得 | `PIServers().DefaultPIServer`、`PIServers()[name]` | [PIServers](https://docs.aveva.com/bundle/af-sdk/page/html/T_OSIsoft_AF_PI_PIServers.htm) |
| PI タグ検索（フィルター） | `PIPoint.FindPIPoints(piServer, nameFilter, sourceFilter=None, attributeNames=None)` → `IEnumerable<PIPoint>`。`*` と `?` のワイルドカードに対応 | [FindPIPoints](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_FindPIPoints_5.htm) |
| PI タグ検索（名前リスト） | `PIPoint.FindPIPoints(piServer, names, attributeNames=None)` → `IList<PIPoint>` | [FindPIPoints](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_FindPIPoints_2.htm) |
| 現在値取得 | `PIPoint.CurrentValue()` → `AFValue` | [CurrentValue](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_CurrentValue.htm) |
| 生データ取得（1時点） | `PIPoint.RecordedValue(time, mode=AFRetrievalMode.Auto)` → `AFValue` | [RecordedValue](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_RecordedValue.htm) |
| 生データ取得 | `PIPoint.RecordedValues(timeRange, boundaryType, filterExpression, includeFilteredValues, maxCount=0)` → `AFValues` | [RecordedValues](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_RecordedValues.htm) |
| 生データ取得（件数指定） | `PIPoint.RecordedValuesByCount(startTime, count, forward, boundaryType, filterExpression, includeFilteredValues)` → `AFValues` | [RecordedValuesByCount](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_RecordedValuesByCount.htm) |
| サマリー取得（期間全体） | `PIPoint.Summary(timeRange, summaryType, calcBasis, timeType)` → `IDictionary<AFSummaryTypes, AFValue>` | [Summary](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_Summary.htm) |
| サマリー取得（一定間隔） | `PIPoint.Summaries(timeRange, summaryDuration, summaryType, calcBasis, timeType)` → `IDictionary<AFSummaryTypes, AFValues>` | [Summaries](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_Summaries.htm) |
| 内挿値取得（1時点） | `PIPoint.InterpolatedValue(time)` → `AFValue` | [InterpolatedValue](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_InterpolatedValue.htm) |
| 内挿値取得（一定間隔） | `PIPoint.InterpolatedValues(timeRange, interval, filterExpression, includeFilteredValues)` → `AFValues` | [InterpolatedValues](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_InterpolatedValues.htm) |
| 内挿値取得（件数指定） | `PIPoint.InterpolatedValuesByCount(timeRange, numberOfValues, filterExpression, includeFilteredValues)` → `AFValues` | [InterpolatedValuesByCount](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_InterpolatedValuesByCount.htm) |
| 内挿値取得（指定時刻） | `PIPoint.InterpolatedValuesAtTimes(times, filterExpression, includeFilteredValues)` → `AFValues` | [InterpolatedValuesAtTimes](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_InterpolatedValuesAtTimes.htm) |
| プロット値取得 | `PIPoint.PlotValues(timeRange, intervals)` → `AFValues` | [PlotValues](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_PlotValues.htm) |
| 一括取得（単一値） | `PIPointList` の `CurrentValue()` / `RecordedValue(requestedTime, mode=AFRetrievalMode.Auto)` / `InterpolatedValue(requestedTime)` → `AFListResults<PIPoint, AFValue>`（`PIPointList` と同じ順で結果を返し、PI Point 単位のエラーは `Errors` と `Results` の Bad 値の両方に記録する） | [AFListResults](https://docs.aveva.com/bundle/af-sdk/page/html/T_OSIsoft_AF_AFListResults_2.htm) |
| 一括取得（複数値） | `PIPointList` の `RecordedValues` / `RecordedValuesByCount` / `Summary` / `Summaries` / `InterpolatedValues` / `InterpolatedValuesByCount` / `InterpolatedValuesAtTimes` / `PlotValues`。引数は単一版に `pagingConfig: PIPagingConfiguration` を加えたもので、戻り値は PI Point ごとの結果の `IEnumerable`（`Summary` は `IEnumerable<IDictionary<AFSummaryTypes, AFValue>>`、`Summaries` は `IEnumerable<IDictionary<AFSummaryTypes, AFValues>>`） | [PIPointList](https://docs.aveva.com/bundle/af-sdk/page/html/T_OSIsoft_AF_PI_PIPointList.htm)、[PIPointList.Summary](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPointList_Summary.htm) |

### 列挙型（リファレンス記載の値）

- `AFSummaryTypes`（フラグ）: `None=0`, `Total=1`, `Average=2`, `Minimum=4`, `Maximum=8`, `Range=16`, `StdDev=32`, `PopulationStdDev=64`, `Count=128`, `PercentGood=8192`, `TotalWithUOM=16384`, `All=24831`, `AllForNonNumeric=8320`
- `AFCalculationBasis`: `TimeWeighted=0`, `EventWeighted=1`, `TimeWeightedContinuous=2`, `TimeWeightedDiscrete=3`, `EventWeightedExcludeMostRecentEvent=4`, `EventWeightedExcludeEarliestEvent=5`, `EventWeightedIncludeBothEnds=6`
- `AFTimestampCalculation`: `Auto=0`, `EarliestTime=1`, `MostRecentTime=2`
- `AFBoundaryType`: `Inside=0`, `Outside=1`, `Interpolated=2`
- `AFRetrievalMode`: `Auto=0`, `AtOrBefore=1`, `AtOrAfter=2`, `Exact=4`, `Before=6`, `After=7`
- `PIPageType`: `TagCount=0`, `EventCount=2`
- `PIPointType`: `Null=0`, `Int16=6`, `Int32=8`, `Float16=11`, `Float32=12`, `Float64=13`, `Digital=101`, `Blob=102`, `Timestamp=104`, `String=105`

## リファレンスに基づく再現すべき挙動

- **PI Point の検索**: 名前の検索は大文字・小文字を区別しない（[PI Server: Case sensitivity](https://docs.aveva.com/bundle/pi-server-s-da-admin/page/1019282.html)）。名前リストの `FindPIPoints` は名前が完全一致した PI Point だけを返し、存在しない名前とワイルドカード（`*` / `?`）を含む名前は例外にせず結果から除く（[FindPIPoints(PIServer, IEnumerable<String>, IEnumerable<String>)](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_FindPIPoints_2.htm)）。PI Point 名に使えない文字（`` * ? ; { } [ ] | \ ` ' " ``）を含む `FakePoint` は登録できない（`ValueError`）
- **サーバー取得**: `PIServers()[name]` で存在しない名前を指定した場合は、例外ではなく `None`（.NET の `null`）を返す（[PIServers.Item(String)](https://docs.aveva.com/bundle/af-sdk/page/html/P_OSIsoft_AF_PI_PIServers_Item_2.htm)）
- **現在値・単一記録値**: `CurrentValue` は現在時刻における PI Point の値を返す。`RecordedValue` は `AFRetrievalMode` に従って 1 件の記録値を返し、タイムスタンプは取得した記録値の時刻とする
- **時間の向き**: `timeRange` の開始時刻が終了時刻より後の場合、結果は時刻の降順で返す（RecordedValues / InterpolatedValues / InterpolatedValuesByCount / PlotValues）
- **maxCount**: `0` は全件を返す。上限を超えた場合、昇順なら古い方から、降順なら新しい方から返す。負の値は `ArgumentOutOfRangeException`
- **該当なし**: RecordedValues / RecordedValuesByCount / PlotValues で該当する値がない場合は、例外ではなく空の `AFValues` を返す
- **件数指定の生データ取得（`RecordedValuesByCount`）**: `startTime` から `forward=True` なら未来方向（昇順）、`forward=False` なら過去方向（降順）に最大 `count` 件の記録値を返す。`count <= 0` は `ArgumentException`
- **内挿の間隔**: 正の間隔は開始側から、負の間隔は終了側から刻む。返す順序は `timeRange` の向きに従う
- **内挿値の時刻**: `InterpolatedValue` の値のタイムスタンプは指定した時刻とする。`InterpolatedValues` は範囲の端を含み、間隔で割り切れない端は含めない（リファレンスの表: `Y`〜`T` を `5h` 間隔なら `Y`, `Y+5h`, …, `Y+20h`、`-5h` 間隔なら `T-20h`, …, `T`）
- **件数指定の内挿値取得（`InterpolatedValuesByCount`）**: `timeRange` 全体にわたって等間隔に `numberOfValues` 件の内挿値を返す。`numberOfValues <= 0` は `ArgumentException`
- **指定時刻の内挿**: `InterpolatedValuesAtTimes` は `times` の順に値を返す。`times` が `None` の場合は `ArgumentNullException`、単調でない（昇順・降順のどちらでもない）場合は `ArgumentException`
- **プロット値（`PlotValues`）**: `timeRange` を `intervals` 個の区間に分け、各区間から最大 5 点（先頭・末尾・最大値・最小値・例外点〔Bad 状態またはデジタルステート〕最大 1 件。重複する点は 1 件にまとめる）を返す。`intervals <= 0` は `ArgumentOutOfRangeException`。単一呼び出しでは `ArcMaxCollect` の上限を受ける（[PIPoint.PlotValues](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_PlotValues.htm)・[PIPointList.PlotValues](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPointList_PlotValues.htm)）
- **サマリー**: `summaryType` が `None` の場合は `ArgumentOutOfRangeException`。計算できなかったサマリー種別は、例外ではなく、`Status=Bad` の `AFValue` をその種別の結果として返す（[Data Call Error Handling](https://docs.aveva.com/bundle/af-sdk/page/html/data-call-error-handling.htm) の Summary / Summaries の規則）
- **サマリーの区間**: 正の間隔は早い方の端から、負の間隔は遅い方の端から刻み、範囲に収まらない端数の区間は返さない。返す順序は `timeRange` の向きに従う（Summaries のリファレンスの表: `Y`〜`T` を `5h` 間隔なら `Y`〜`Y+5h`, …, `Y+15h`〜`Y+20h`）。`h` 以下は UTC で等間隔、`d` 以上は現地時刻の暦
- **一括取得**:
  - 単一値（`CurrentValue` / `RecordedValue` / `InterpolatedValue`）は `AFListResults<PIPoint, AFValue>` を返し、`Results` の順序は `PIPointList` と一致する。PI Point 単位のエラー（`PIException`）は `HasErrors=True` として `Errors` に記録し、`Results` の対応位置にもエラーを包んだ Bad 値の `AFValue` を入れる（Data Call Error Handling の「PIPointList」の規則）
  - 複数値（`RecordedValues` / `RecordedValuesByCount` / `InterpolatedValues` / `InterpolatedValuesByCount` / `InterpolatedValuesAtTimes` / `PlotValues` / `Summary` / `Summaries`）は結果の順序が `PIPointList` と一致する保証がなく、重複した PI Point は1回分しか返さない。各結果の `PIPoint` プロパティで対応づける。`pagingConfig` が `None` の場合は `ArgumentNullException`
  - 複数値の結果の順序は、`PIPointList` で最初に現れた順とする（リファレンスの Remarks の例では PI Data Archive ごとにまとめた順で、その中はリストで最初に現れた順。複数 PI Server にまたがる一括取得は当面の非対応のため `FakeNotSupportedError`）
  - 引数の不正（間隔が 0、`times` が単調でない、`count <= 0`、`numberOfValues <= 0`、`intervals <= 0` など）は呼び出し全体の例外にする。PI Point 単位のエラー（`PIException`）だけを、その PI Point の結果として Bad 値に包む（Data Call Error Handling の「Invalid request: Affects the entire method call」）
  - 包み方は Data Call Error Handling の規則に従う: 単一値はエラーの `AFValue`、複数値はエラーの値 1 件だけの `AFValues`、`Summary` は要求した各サマリー種別にエラーの `AFValue`、`Summaries` は要求した各サマリー種別にエラーの値 1 件だけの `AFValues`
  - 複数値の一括取得が返す `IEnumerable` は遅延評価で **1 回限りしか反復できない**（[List / Bulk Data Methods Overview](https://docs.aveva.com/bundle/af-sdk/page/html/bulk-data-methods-overview.htm)）。引数の不正は呼び出し時に即座に送出し、各 PI Point のデータ取得は反復時に 1 件ずつ行う。2 回目の反復を試みると `InvalidOperationException` を送出する
  - `PIPagingConfiguration` はリファレンスの 3 つのコンストラクターとプロパティ（`PageType`・`PageSize`・`MaximumRetries`〔既定 5、非負整数〕・`OperationTimeoutOverride`・`KeepAliveTimeout`・`BulkPayloadPercentThreshold`・読み取り専用の `Error`）を再現する（[PIPagingConfiguration](https://docs.aveva.com/bundle/af-sdk/page/html/T_OSIsoft_AF_PI_PIPagingConfiguration.htm)）。ページング設定自体は性能のための指定であり、疑似では返すデータの順序・内容には影響しない。バルク操作全体が失敗した場合（`bulk_error` 設定時）は `Error` に真の例外を格納し、`OperationCanceledException` を送出する

## 当面の非対応

- `filterExpression`（Performance Equation 構文）のうち、下記「フィルター式」の対応範囲外の構文（関数、`^`、`mod`、`in`、`if-then-else`、時刻式、ほかの PI Point の参照）は明示的にエラーにする
- `FindPIPoints` のクエリ構文（`PIPointQuery`、クエリ文字列）、ID 指定による検索
- `AFTimeIntervalDefinition` を引数に取るオーバーロード、`FilteredSummaries`
- 複数 PI Server にまたがる一括取得

## 大規模データ取得向けの拡張

大規模データ取得機能（[docs/large-data-retrieval-design.md](../../docs/large-data-retrieval-design.md)）の仕様テストに向けた疑似 AF SDK 側の拡張（`PIPagingConfiguration` の全コンストラクター・プロパティ・`OperationCanceledException` と `Error`、`ArcMaxCollect` 上限模擬、一括取得の遅延評価 1 回限りイテレーター、`PIPoint.PlotValues` / `PIPointList.PlotValues`、Step 5 向けの期間全体のサマリーの一括取得 `PIPointList.Summary`）はすべて実装済み。

## 時刻文字列（AFTime / AFTimeRange / AFTimeSpan）

リファレンス（[AFTime.Parse](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_Time_AFTime_Parse.htm)）の構文のうち、以下のサブセットに対応する。範囲外の文字列は明示的にエラーにする。

- 日時部: `*`（現在時刻）、`Today` / `T`、`Yesterday` / `Y`（現地時刻の 0 時）、ISO 8601 の絶対時刻（タイムゾーン指定がなければ現地時刻として解釈）。空文字と `None` は `*` と同じ
- 間隔部: `[+|-]<数値><単位>` の繰り返し。単位は `ms` / `s` / `m` / `h`（小数可）、`d` / `w` / `mo` / `y`（整数のみ）。単位は短縮名・単数形・複数形のいずれも可。符号を省略した要素は `+`（`5h10m` は `5h+10m`）
- 日時部と間隔部の組み合わせ: `*` / `T` / `Y` の後に間隔部を続けられる。ISO 8601 の絶対時刻に間隔部を続ける場合は、絶対時刻を引用符で囲む（`'2026-01-01T00:00:00Z'+1h`）
- 日時部を省略する場合は先頭の符号を必須とし、現在時刻からの相対時刻とする（`-1h`）
- `AFTimeRange` の文字列指定は、リファレンスの相対指定の規則に従う。開始時刻が `*` なしで `+` / `-` から始まる場合は終了時刻からの相対、終了時刻が `*` なしで `+` / `-` から始まり開始時刻がそうでない場合は開始時刻からの相対
- `AFTimeSpan.Parse` は間隔部のみを受け付ける。空文字と `None` は 0
- 例: `*`、`*-1d`、`T+8h`、`Y`、`-1h`、`2026-01-01T00:00:00Z`
- 現在時刻とタイムゾーンは `afsdk_fake` の実行環境に注入し、結果を決定的にする（既定は UTC）
- `ms` / `s` / `m` / `h` の間隔は UTC で等間隔、`d` 以上の間隔は現地時刻の暦で数える（リファレンスの Summaries / InterpolatedValues の記載どおり）
- 非対応: 曜日名・月名・日（1〜31）・年（4 桁）だけの指定、カルチャー依存の日付書式、`hh:mm:ss` 形式や数値だけの間隔、`wd` / `yd` の間隔

## 値・品質

- `AFValueStatus`（[リファレンス](https://docs.aveva.com/bundle/af-sdk/page/html/T_OSIsoft_AF_Asset_AFValueStatus.htm)）: `Bad=0`, `Questionable=64`, `Good=192`, `QualityMask=192`, `SubstatusMask=60`, `BadSubstituteValue=60`, `UncertainSubstituteValue=8`, `Substituted=24`, `Constant=3`, `Annotated=32768`
- `PIPointType`（[リファレンス](https://docs.aveva.com/bundle/af-sdk/page/html/T_OSIsoft_AF_PI_PIPointType.htm)）: `Null=0`, `Int16=6`, `Int32=8`, `Float16=11`, `Float32=12`, `Float64=13`, `Digital=101`, `Timestamp=104`, `String=105`, `Blob=102`
- 疑似 PI Server に投入する記録値は、既定で `Good` とする
- デジタルステート（SYSTEM デジタルステートを含む）の値は `AFEnumerationValue`（`Name`, `Value`）で表す
- `AFValue` の `IsGood` / `Questionable` / `Substituted` / `Annotated` は `Status` から導出する。`IsGood` は品質ビットが `Bad` 以外（`Questionable` の値も真）、`Questionable` は品質ビットが `Questionable`（[IsGood](https://docs.aveva.com/bundle/af-sdk/page/html/P_OSIsoft_AF_Asset_AFValue_IsGood.htm) / [Questionable](https://docs.aveva.com/bundle/af-sdk/page/html/P_OSIsoft_AF_Asset_AFValue_Questionable.htm) の Remarks の式）、`Substituted` はサブステータスビット（`SubstatusMask`。定義されたサブステータスは置き換えのみで、ビット値は品質により異なる）のいずれかが立っている、`Annotated` は `Annotated` ビットが立っている場合に真とする
- SYSTEM デジタルステート（`No Data`=248、`Pt Created`=253、`I/O Timeout`=246、`Shutdown`=254、`Calc Failed`=249、`Bad Input`=255 など）は Bad 値として扱う（[PI Server: SYSTEM digital state set](https://docs.aveva.com/bundle/pi-server-s-da-admin/page/1022870.html)）
- 一括取得で一部の PI Point だけが失敗した場合は（「リファレンスに基づく再現すべき挙動」の一括取得を参照）、例外ではなく、`Status=Bad` でエラーを `Value` に持つ `AFValue` を、その PI Point の結果として返す（[Data Call Error Handling](https://docs.aveva.com/bundle/af-sdk/page/html/data-call-error-handling.htm)）

## 内挿

- Step OFF（数値型の既定）: 前後の記録値の間を線形補間する（[PI Server: Step attribute](https://docs.aveva.com/bundle/pi-server-s-da-admin/page/1020817.html)）
- Step ON: 次の記録値まで直前の記録値を保持する。非数値型（Digital / String / Timestamp）は常に Step ON
- 最初の記録値より前の時刻: `Pt Created` または `No Data` を返す（[PI DataLink: Interpolated values](https://docs.aveva.com/bundle/pi-datalink/page/1013706.html)）
- 最後の記録値より後の時刻: 最新の記録値を返す
- RecordedValues の範囲がサーバーの現在時刻を含み、最新の記録値が現在時刻より前の場合、`Interpolated` / `Outside` 境界では現在時刻の 1 秒後に `No Data` の Bad 値を追加する（RecordedValues のリファレンス）

## サマリー

- 時間重み付け（`TimeWeighted`）: 各値をその値が有効な時間で重み付けする。境界には必要に応じて内挿値を生成し、内挿方法は PI Point の Step 属性に従う。`TimeWeightedContinuous` は常に線形補間、`TimeWeightedDiscrete` は常に直前値保持（AFCalculationBasis のリファレンス）
- イベント重み付け（`EventWeighted`）: 各記録値を等しく重み付けし、内挿しない。範囲内に記録値が 1 件以上必要（標準偏差は 2 件以上）。区間の端にちょうどあるイベントの扱いは AFCalculationBasis の記載に従う
  - 区間が 1 つだけ（`Summary`、または区間が 1 つの `Summaries`）: どの `EventWeighted*` でも両端のイベントを含める
  - 区間が複数の `EventWeighted`: 結果が昇順なら開始時刻のイベントを含めて終了時刻のイベントを除き、降順なら終了時刻のイベントを含めて開始時刻のイベントを除く
  - 区間が複数の `EventWeightedExcludeMostRecentEvent` / `EventWeightedExcludeEarliestEvent` / `EventWeightedIncludeBothEnds`: それぞれ終了時刻のイベントを除く / 開始時刻のイベントを除く / 両端を含める
- Bad 値は計算から除外する（[AF Analytics: StDev](https://docs.aveva.com/bundle/pi-server-l-af-analytics/page/1020809.html) など）
- `PercentGood`: 時間重み付けでは Good だった時間の割合、イベント重み付けでは Good だったイベント数の割合
- `Count`: イベント重み付けではイベント数、時間重み付けではイベントの有効時間の合計（秒）
- `Total`（時間重み付け）: 値を「単位/日」とみなして時間積分する（[TagTot](https://docs.aveva.com/bundle/pi-server-l-da-smt/page/1021138.html)、[Conversion](https://docs.aveva.com/bundle/pi-server-s-da-admin/page/1019294.html)）。Bad 値を含む場合は、Good だった時間の割合で割って補正する（Summary のリファレンス）
- `Range`: `Maximum - Minimum`
- `StdDev` は標本標準偏差、`PopulationStdDev` は母標準偏差（AFSummaryTypes の記載と、AF Analytics の SStDev / PStDev）
- 非数値の PI Point で使えるのは `Count` と `PercentGood`（`AFSummaryTypes.AllForNonNumeric` の定義に合わせる。Summary のリファレンスの Remarks は `Count` のみと記載）。それ以外の種別は `Calc Failed` の Bad 値を返す
- `TotalWithUOM`: 単位（UOM）は対象外のため `Total` と同じ値を返す（リファレンスの「入力に単位がない場合は Total と同じ」）
- 戻り値のタイムスタンプは `AFTimestampCalculation` に従う（`Auto` は Minimum / Maximum ではその値の時刻、それ以外は区間の開始時刻。`EarliestTime` は区間の開始時刻、`MostRecentTime` は区間の終了時刻）

## フィルター式（filterExpression）

`RecordedValues` / `RecordedValuesByCount` / `InterpolatedValues` / `InterpolatedValuesByCount` / `InterpolatedValuesAtTimes`（一括取得を含む）の `filterExpression` は、真偽を返す Performance Equation の式として評価し、偽になった値を結果から除く（[PI DataLink: Filter expressions](https://docs.aveva.com/bundle/pi-datalink/page/1013675.html)）。`None` と空文字はフィルターなし。

- 対応する構文（PI Server の Performance equation の文書: [オペランド](https://docs.aveva.com/bundle/pi-server-f-da-smt/page/1020216.html)、[算術演算子](https://docs.aveva.com/bundle/pi-server-f-da-smt/page/1019133.html)、[関係演算子](https://docs.aveva.com/bundle/pi-server-f-da-smt/page/1021114.html)、[前置演算子](https://docs.aveva.com/bundle/pi-server-f-da-smt/page/1021116.html)、[and / or](https://docs.aveva.com/bundle/pi-server-f-da-smt/page/1019137.html)、[優先順位](https://docs.aveva.com/bundle/pi-server-f-da-smt/page/1020222.html)）
  - オペランド: 数値（`1342`、`98.6`、`.0015`、`1.2e2`）、単一引用符のタグ名（取得対象の PI Point 自身のみ。大文字・小文字は区別しない）、二重引用符の文字列（`""` で `"` を表す）、括弧
  - 演算子（優先順位の高い順）: 単項 `-`・`Not` > `*`・`/` > `+`・`-` > `<`・`<=`・`=`・`<>`・`>=`・`>` > `And` > `Or`（キーワードは大文字・小文字を区別しない）
  - 関係演算子は真なら 1、偽なら 0 を返す。`And` / `Or` は両方が整数ならビット演算、それ以外は真偽（0 以外が真）で 1 / 0 を返す。`Not` は 0 なら 1、それ以外は 0
- 評価する値: `RecordedValues` / `RecordedValuesByCount` は記録値（境界の値を含む。RecordedValues のリファレンスの「the events returned for the boundary condition specified are passed through the filter」）、`Interpolated*` は各時刻の内挿値
- `includeFilteredValues` が真の場合、連続して除かれた値の先頭だけを、その時刻の SYSTEM デジタルステート `Filtered`（244）の Bad 値として返す（RecordedValues のリファレンスの Remarks。[SYSTEM digital state set](https://docs.aveva.com/bundle/pi-server-s-da-admin/page/1022870.html)）
- 式の構文の誤り（括弧の対応がないなど）は `PIException`（PI Point 単位のエラー。一括取得ではその PI Point の結果に包む）

## AF の階層

- 階層は PI System → AF データベース → 要素（入れ子）→ 属性（入れ子）。パスは `GetPath()` で `\\PI System\データベース\要素\子要素|属性|子属性` の形にする（要素は `\`、属性は `|` で区切る。[Path Syntax Overview](https://docs.aveva.com/bundle/af-sdk/page/html/path-syntax-overview.htm)）
- コレクションの `[name]` は、見つからない場合に例外ではなく `None`（.NET の `null`）を返す（[PISystems.Item(String)](https://docs.aveva.com/bundle/af-sdk/page/html/P_OSIsoft_AF_PISystems_Item_2.htm) の「returns the default value」）
- `AFElements` / `AFAttributes` の `[文字列]` は名前に加えてパスも受け付ける（AFElements の Remarks）。疑似では、そのコレクションの親からの相対パス（`子\孫`、属性は `子|孫`）に対応し、`..\` や `\\` で始まるパスは `FakeNotSupportedError` とする
- `AFElement.Parent` は親要素。AF データベース直下の要素では `None`（AFElement.Parent のリファレンス）
- `AFAttribute.PIPoint` は PI Point データ参照の PI Point。PI Point が設定されていない属性では `None`（AFAttribute.PIPoint のリファレンス）
- `AFAttribute.GetValue()`: PI Point データ参照ではその PI Point のスナップショット（`PIPoint.CurrentValue()`、AFAttribute.GetValue のリファレンス）、データ参照のない属性では設定された静的な値を返す

## 未確定の事項

公式の文書で確認できなかったため、以下は疑似 AF SDK の独自仕様として実装している。本物の AF SDK で確認する手段はないため、公式の文書を読み直して確定できたものから仕様に反映する。ラッパー（adapters / core）は、これらの挙動に依存しないように作る。

- 内挿する時刻の前後どちらかの記録値が Bad の場合の結果（暫定: 直前の記録値が Bad ならその Bad 値、直後の記録値だけが Bad なら直前の値を保持）
- 時間重み付け標準偏差の具体的な計算式（暫定: 値の時間変化（線形補間または直前値保持）に沿って時間で積分した分散の平方根。時間重み付けでは `StdDev` と `PopulationStdDev` を同じ値とする）
- 時間重み付けサマリーで、区間の開始時刻より前に記録値がない場合の扱い（暫定: 最初の記録値までは `No Data` の Bad 値として計算から除外する。`PercentGood` が下がり、`Total` は Good の割合で補正される）
- サマリーを計算できない場合の Bad 値（暫定: Good な値・イベントがない場合は `No Data`、標準偏差でイベントが 2 件未満の場合と非数値の PI Point で非対応の種別を要求した場合は `Calc Failed`）。Good な値がなくても `Count` は 0、時間重み付けの `PercentGood` は 0 を返し、イベント重み付けで区間にイベントがない場合の `PercentGood` は `No Data`
- `Count` と `PercentGood` の数え方（暫定: `Count` は Good なイベント数、または Good だった時間の合計（秒）。AFSummaryTypes のリファレンスは「イベント数の合計」「イベントの有効時間の合計」とだけ記載し、Bad 値の扱いと時間の単位は記載がない）
- イベント重み付けの `Total`（暫定: Good なイベントの値の合計）
- サマリーの値の型と状態（暫定: 計算できた値はすべて `float` で、状態は `Good`。`PercentGood` が 100 未満でも `Questionable` にしない）
- 区間の「開始時刻」「終了時刻」（暫定: `timeRange` の向きによらず、早い方を開始時刻、遅い方を終了時刻とする）
- `Minimum` / `Maximum` で同じ値が複数回現れる場合のタイムスタンプ（暫定: 最も早い時刻）
- `Summaries` の間隔が 0（時刻が進まない間隔）の場合（暫定: `InterpolatedValues` と同じく `ArgumentException`）
- ワイルドカード検索の結果の順序（暫定: 登録順）
- `PIServers()[name]` で名前の大文字・小文字を区別するか（暫定: 区別しない）
- `RecordedValues` の境界: `Outside` は範囲の端にちょうど記録値がない場合に限り外側の記録値を加える。`Interpolated` は範囲の端にちょうど記録値がない場合に限り内挿値を加える（いずれも暫定）
- `RecordedValues` の範囲が現在時刻を含む場合: `Interpolated` では現在時刻より後の端の内挿値を返さず、`No Data` を現在時刻の 1 秒後に加える（暫定）
- 整数型（`Int16` / `Int32`）の PI Point を線形補間した値の型（暫定: `float`）
- 最初の記録値より前の時刻の内挿値（暫定: `No Data`。リファレンスは `Pt Created` または `No Data` で、疑似は PI Point の作成時刻を扱わないため常に `No Data`）
- `InterpolatedValues` の間隔が 0（または暦の要素と固定長の要素が打ち消し合って時刻が進まない）の場合（暫定: `ArgumentException`）
- `InterpolatedValues` で `1mo` などの暦の間隔を月末から刻む場合の日付（暫定: 直前の時刻に間隔を繰り返し加える。1/31 から `1mo` なら 2/28, 3/28, …）
- `InterpolatedValuesAtTimes` の「単調」に同じ時刻の重複を含めるか（暫定: 重複を許し、指定どおりの件数を返す）
- 一括取得でエラーを包んだ `AFValue` のタイムスタンプ（暫定: `None`）
- 静的な属性の `GetValue()` のタイムスタンプ（暫定: `AFTime.MinValue` と同じ 1970-01-01 UTC）と状態（暫定: `Good`）
- AF の階層のコレクションの `[name]` で大文字・小文字を区別するか（暫定: 区別しない）。コレクションの順序（暫定: 登録順）
- `AFAttribute.PIPoint` の PI Point を解決できない場合の「error is generated」の具体的な例外（暫定: `PIException`）
- フィルター式の評価の細部（いずれも暫定）: 数値以外（デジタルステート・文字列・Bad 値）を含む算術演算と `Not` / `And` / `Or` はエラー値になり、式の結果がエラー値または数値以外ならその値を除く。関係演算子は数値どうし、または文字列どうし（デジタルステートは状態名で比べる。大文字・小文字を区別しない）を比べ、型が異なれば偽（0）。0 による除算はエラー値
- フィルター式の構文の誤りの例外（暫定: `PIException`）
- フィルター式と `maxCount` / `count` の関係（暫定: フィルターを適用した後の件数で数える）
- `PIPagingConfiguration` の不正な値の例外型（`PageSize <= 0`、`MaximumRetries < 0`、`OperationTimeoutOverride` / `KeepAliveTimeout` が 0 以下、`BulkPayloadPercentThreshold` が 1〜100 の範囲外。公式文書は `MaximumRetries` が非負であることのみ明記し例外型の記載がないため、暫定ですべて `ArgumentOutOfRangeException` とする）
- 一括取得の戻り値の `IEnumerable` を 2 回反復したときの具体的な例外型（リファレンスは「exception」とだけ記載するため、暫定で `InvalidOperationException` とする）と、引数の不正による例外の送出時点（暫定: 引数不正は呼び出し時に即座に送出し、各 PI Point の取得と `OperationCanceledException` は反復時に遅延評価する）
- `ArcMaxCollect` の適用対象とフィルター式との関係（暫定: `RecordedValues` / `RecordedValuesByCount` / `InterpolatedValues` / `InterpolatedValuesByCount` / `InterpolatedValuesAtTimes` / `PlotValues` でフィルター・`maxCount` / `count`・区間抽出適用後の返却件数が上限を超えたときに `PIException("[-11091] Event collection exceeded the maximum allowed.")` を送出する）
- `PlotValues` の区間分割と境界・例外点の細部（いずれも暫定）: `low = min(start, end)`〜`high = max(start, end)` を `intervals` 等分し、前半区間は半開区間 `[t_i, t_{i+1})`、最終区間は閉区間 `[t_{n-1}, high]` に属する記録値だけから抽出する（記録値がない区間や両端に記録値がない場合の内挿値補完は行わない）。ゼロ幅範囲（`start == end`）は単一区間とみなす。最大・最小は Good かつ有限数値のイベントから最も早いものを、例外点は Bad 状態の先頭（なければデジタルステートの先頭）を選び、区間内は時系列順に並べて `start > end` なら全体を逆順にする
- `RecordedValuesByCount` の `Outside` / `Interpolated` 境界値を含めたときの件数上限（暫定: 境界値を含めて最大 `count` 件とする。`startTime` に記録値がなく `Outside` の場合は、`forward=True` なら直前、`forward=False` なら直後の記録値を先頭に加える）
- `InterpolatedValuesByCount` で `numberOfValues=1` のときの時刻（暫定: `timeRange.StartTime` の 1 点を返す。`numberOfValues >= 2` は両端を含めて `timeRange` を `numberOfValues - 1` 等分し、`timeRange` の向きに従う）
- `CurrentValue` の取得対象（暫定: 実行環境の現在時刻 `now` 以前の最新記録値を返し、記録値がない場合は `now` の `No Data` の Bad 値を返す）
- `RecordedValue` の `AFRetrievalMode.Auto` と該当記録値がない場合の結果（暫定: `Auto` は `AtOrBefore` として扱い、どのモードでも該当する記録値がない場合（`Exact` で一致しない場合を含む）は指定時刻の `No Data` の Bad 値を返す）
