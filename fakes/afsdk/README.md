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

## 対象範囲

- 対象: PI Data Archive（PI Server・PI Point・時系列データ）の読み取り
- 対象外: AF の要素・属性の階層（`AFDatabase` / `AFElement` / `AFAttribute`）、データの書き込み、非同期版メソッド（`*Async`）

### 名前空間と主なクラス

| 名前空間 | クラス・列挙型 |
| --- | --- |
| `OSIsoft.AF.PI` | `PIServers`, `PIServer`, `PIPoint`, `PIPointList`, `PIPointType`, `PIPagingConfiguration`, `PIPageType` |
| `OSIsoft.AF.Data` | `AFSummaryTypes`, `AFCalculationBasis`, `AFTimestampCalculation`, `AFBoundaryType` |
| `OSIsoft.AF.Asset` | `AFValue`, `AFValues` |
| `OSIsoft.AF.Time` | `AFTime`, `AFTimeRange`, `AFTimeSpan` |

### 機能と再現する API

| 機能 | API | リファレンス |
| --- | --- | --- |
| サーバー取得 | `PIServers().DefaultPIServer`、`PIServers()[name]` | [PIServers](https://docs.aveva.com/bundle/af-sdk/page/html/T_OSIsoft_AF_PI_PIServers.htm) |
| PI タグ検索（フィルター） | `PIPoint.FindPIPoints(piServer, nameFilter, sourceFilter=None, attributeNames=None)` → `IEnumerable<PIPoint>`。`*` と `?` のワイルドカードに対応 | [FindPIPoints](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_FindPIPoints_5.htm) |
| PI タグ検索（名前リスト） | `PIPoint.FindPIPoints(piServer, names, attributeNames=None)` → `IList<PIPoint>` | [FindPIPoints](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_FindPIPoints_2.htm) |
| 生データ取得 | `PIPoint.RecordedValues(timeRange, boundaryType, filterExpression, includeFilteredValues, maxCount=0)` → `AFValues` | [RecordedValues](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_RecordedValues.htm) |
| サマリー取得（期間全体） | `PIPoint.Summary(timeRange, summaryType, calcBasis, timeType)` → `IDictionary<AFSummaryTypes, AFValue>` | [Summary](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_Summary.htm) |
| サマリー取得（一定間隔） | `PIPoint.Summaries(timeRange, summaryDuration, summaryType, calcBasis, timeType)` → `IDictionary<AFSummaryTypes, AFValues>` | [Summaries](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_Summaries.htm) |
| 内挿値取得（1時点） | `PIPoint.InterpolatedValue(time)` → `AFValue` | [InterpolatedValue](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_InterpolatedValue.htm) |
| 内挿値取得（一定間隔） | `PIPoint.InterpolatedValues(timeRange, interval, filterExpression, includeFilteredValues)` → `AFValues` | [InterpolatedValues](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_InterpolatedValues.htm) |
| 内挿値取得（指定時刻） | `PIPoint.InterpolatedValuesAtTimes(times, filterExpression, includeFilteredValues)` → `AFValues` | [InterpolatedValuesAtTimes](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_InterpolatedValuesAtTimes.htm) |
| 一括取得 | `PIPointList` の `RecordedValues` / `Summaries` / `InterpolatedValues` / `InterpolatedValuesAtTimes`。引数は単一版に `pagingConfig: PIPagingConfiguration` を加えたもので、戻り値は PI Point ごとの結果の `IEnumerable` | [PIPointList](https://docs.aveva.com/bundle/af-sdk/page/html/T_OSIsoft_AF_PI_PIPointList.htm) |

### 列挙型（リファレンス記載の値）

- `AFSummaryTypes`（フラグ）: `None=0`, `Total=1`, `Average=2`, `Minimum=4`, `Maximum=8`, `Range=16`, `StdDev=32`, `PopulationStdDev=64`, `Count=128`, `PercentGood=8192`, `TotalWithUOM=16384`, `All=24831`, `AllForNonNumeric=8320`
- `AFCalculationBasis`: `TimeWeighted=0`, `EventWeighted=1`, `TimeWeightedContinuous=2`, `TimeWeightedDiscrete=3`, `EventWeightedExcludeMostRecentEvent=4`, `EventWeightedExcludeEarliestEvent=5`, `EventWeightedIncludeBothEnds=6`
- `AFTimestampCalculation`: `Auto=0`, `EarliestTime=1`, `MostRecentTime=2`
- `AFBoundaryType`: `Inside=0`, `Outside=1`, `Interpolated=2`
- `PIPageType`: `TagCount=0`, `EventCount=2`

## リファレンスに基づく再現すべき挙動

- **時間の向き**: `timeRange` の開始時刻が終了時刻より後の場合、結果は時刻の降順で返す（RecordedValues / InterpolatedValues）
- **maxCount**: `0` は全件を返す。上限を超えた場合、昇順なら古い方から、降順なら新しい方から返す。負の値は `ArgumentOutOfRangeException`
- **該当なし**: RecordedValues で該当する値がない場合は、例外ではなく空の `AFValues` を返す
- **内挿の間隔**: 正の間隔は開始側から、負の間隔は終了側から刻む。返す順序は `timeRange` の向きに従う
- **サマリー**: `summaryType` が `None` の場合は `ArgumentOutOfRangeException`。非数値の PI Point で使えるのは `Count` のみ
- **一括取得**: 結果の順序は `PIPointList` の順序と一致する保証がなく、重複した PI Point は1回分しか返さない。各結果の `PIPoint` プロパティで対応づける。`pagingConfig` が `None` の場合は `ArgumentNullException`

## 当面の非対応

- `filterExpression`（Performance Equation 構文）: `None` と空文字のみ受け付け、それ以外は明示的にエラーにする
- `FindPIPoints` のクエリ構文（`PIPointQuery`、クエリ文字列）、ID 指定による検索
- `AFTimeIntervalDefinition` を引数に取るオーバーロード、`FilteredSummaries`、`*ByCount` 系メソッド
- 複数 PI Server にまたがる一括取得

## 実装前に要確認の事項

以下はリファレンスの該当ページを確認してから実装し、確認結果を本 README に追記する。

- 内挿と時間重み付けサマリーの計算方法（Step 属性による違い、Bad 値の扱い、境界の補間）
- `AFTime` / `AFTimeRange` / `AFTimeSpan` が受け付ける時刻文字列（`*`、`*-1d` などの相対時刻）の対応範囲
- 範囲がサーバーの現在時刻を含む場合に返す `NoData` イベントの再現方法
- `AFValue` の品質関連プロパティ（`IsGood`, `Questionable`, `Substituted`, `Annotated`, `Status`）の既定値と組み合わせ
