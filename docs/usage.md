# 使い方ガイド

`afsdk-wrapper` で PI Data Archive のデータを読み取る手順を、例を使って説明する。メソッドの引数・戻り値・例外の一覧（仕様）は [adapters の README](../src/afsdk_wrapper/adapters/README.md)、データ型は [core の README](../src/afsdk_wrapper/core/README.md) を参照。

本ガイドの Python の例は、「本番環境のみ」と書いたものを除いて、上から順に [疑似 AF SDK](../fakes/afsdk/README.md) で実行され、直後の出力例と一致することをテスト（`tests/docs/test_usage_guide.py`）で確認している。

## 必要なもの

- Windows と、AF SDK（`OSIsoft.AFSDK`）が入った PI AF Client
- Python 3.12 以上
- Rust ツールチェーン（ソースからのビルドに必要。計算処理の一部を Rust の拡張モジュールで実装しているため）

## インストール

PyPI には公開していない。[GitHub Releases](https://github.com/takuya109048/AF-SDK-wrapper/releases) の `afsdk-wrapper-vX.Y.Z-win_amd64.zip`（Windows x64 用の wheel・本ガイド・リリースノート）を展開し、wheel を仮想環境にインストールする。`afsdk` の extras で pythonnet が入る（wheel は Python 3.12 以上で共通）。

```bash
python -m venv .venv
```

```bash
.venv\Scripts\activate
```

```bash
python -m pip install "afsdk_wrapper-0.4.0-cp312-abi3-win_amd64.whl[afsdk]"
```

wheel のファイル名はバージョンに合わせて読み替える。ソースからインストールする場合は、リポジトリで `python -m pip install ".[afsdk]"` を実行する（Rust ツールチェーンが必要）。

AF SDK のアセンブリ（`OSIsoft.AFSDK.dll`）が .NET の既定の場所（GAC）で見つからない場合は、環境変数 `AFSDK_ASSEMBLY_DIR` にフォルダーを指定する。

## AF SDK の読み込みと接続

最初に `load_afsdk()` で AF SDK を読み込み、その後で `PIClient` を import する（`PIClient` のモジュールは import 時に AF SDK を必要とするため）。

```python
# 本番環境のみ
from afsdk_wrapper.adapters import load_afsdk

load_afsdk()

from afsdk_wrapper.adapters.client import PIClient

client = PIClient.connect("PIDA01")  # サーバー名を省略すると既定の PI Data Archive
```

- AF SDK や pythonnet が見つからない場合は `AfsdkNotAvailableError`、サーバーが見つからない場合は `ServerNotFoundError` になる
- 一括取得のページサイズは `PIClient.connect("PIDA01", page_size=1000)` で指定できる

## 疑似 AF SDK で試す

PI 環境がなくても、リポジトリの疑似 AF SDK で同じコードを試せる。`fakes/afsdk` を import パスに加え（例: `PYTHONPATH=fakes/afsdk`）、`load_afsdk()` は呼ばずに、疑似 PI Server にデータを登録してから接続する。疑似の現在時刻は既定で 2026-01-01 00:00（UTC）。

```python
from datetime import UTC, datetime, timedelta

from afsdk_fake.server import FakeEvent, FakePoint, register_server
from OSIsoft.AF.PI import PIPointType

day = datetime(2025, 12, 31, tzinfo=UTC)
flow = FakePoint(
    "Plant.Flow",
    PIPointType.Float64,
    point_source="R",
    events=tuple(FakeEvent(day + timedelta(hours=h), 10.0 + h) for h in range(0, 24, 6)),
)
valve = FakePoint(
    "Plant.Valve",
    PIPointType.Int32,
    step=True,
    events=(
        FakeEvent(day, 0),
        FakeEvent(day + timedelta(hours=6), 1),
        FakeEvent.system_state(day + timedelta(hours=12), "I/O Timeout"),
        FakeEvent(day + timedelta(hours=18), 1),
    ),
)
broken = FakePoint("Plant.Broken", error="archive is offline")
register_server("PIDA01", (flow, valve, broken), default=True)

from afsdk_wrapper.adapters.client import PIClient

client = PIClient.connect("PIDA01")
print(client.server_name)
```

```text
PIDA01
```

以降の例は、この疑似データに対する実行結果を示す。

## PI Point の検索

名前フィルター（`*` と `?`、大文字・小文字は区別しない）と Point Source フィルターで検索する。

```python
for point in client.find_points("plant.*"):
    print(point.name, point.point_type.name, point.step)
```

```text
Plant.Flow FLOAT64 False
Plant.Valve INT32 True
Plant.Broken FLOAT32 False
```

## 1 つのタグの値を取得する

タグ名を 1 つ（`str`）渡すと、その PI Point の結果を返す。時刻はタイムゾーン付きの UTC の `datetime`。

```python
current = client.current_value("Plant.Flow")
print(current.point_name, current.value.timestamp.isoformat(), current.value.value)

recorded = client.recorded_values("Plant.Valve", "*-1d", "*")
for value in recorded.values:
    print(value.timestamp.isoformat(), value.value, value.quality.name)
```

```text
Plant.Flow 2025-12-31T18:00:00+00:00 28.0
2025-12-31T00:00:00+00:00 0 GOOD
2025-12-31T06:00:00+00:00 1 GOOD
2025-12-31T12:00:00+00:00 DigitalState(name='I/O Timeout', code=246) BAD
2025-12-31T18:00:00+00:00 1 GOOD
```

- 品質が Bad の値も結果から除かれず、`quality=Quality.BAD` の値として返る。SYSTEM デジタルステート（`I/O Timeout` など）は `DigitalState` になる
- 集計などで Good の値だけを使う場合は、利用者側で `quality` を見て除く

```python
from afsdk_wrapper.core import Quality

good = [value.value for value in recorded.values if value.quality is Quality.GOOD]
print(good)
```

```text
[0, 1, 1]
```

## 内挿値

一定間隔の内挿値は `interpolated_values`、指定した時刻の内挿値は `interpolated_values_at_times` で取得する。間隔は `timedelta` または AF SDK の間隔文字列（`"6h"`、`"1d"` など）。

```python
interpolated = client.interpolated_values("Plant.Flow", "*-1d", "*", "6h")
for value in interpolated.values:
    print(value.timestamp.isoformat(), value.value)

at_times = client.interpolated_values_at_times(
    "Plant.Flow", [day + timedelta(hours=3), day + timedelta(hours=9)]
)
print([value.value for value in at_times.values])
```

```text
2025-12-31T00:00:00+00:00 10.0
2025-12-31T06:00:00+00:00 16.0
2025-12-31T12:00:00+00:00 22.0
2025-12-31T18:00:00+00:00 28.0
2026-01-01T00:00:00+00:00 28.0
[13.0, 19.0]
```

## 条件で値を絞り込む

記録値・内挿値の取得メソッドは `filter_expression` で値を絞り込める。式は AF SDK の `filterExpression`（Performance Equation の真偽の式）としてそのまま渡され、偽になった値が除かれる。`include_filtered=True` にすると、除かれた区間の先頭に `Filtered` の Bad 値が入る。

```python
high = client.recorded_values("Plant.Flow", "*-1d", "*", filter_expression="'Plant.Flow' > 20")
print([value.value for value in high.values])

open_only = client.recorded_values(
    "Plant.Valve", "*-1d", "*", filter_expression="'Plant.Valve' = 1", include_filtered=True
)
for value in open_only.values:
    print(value.timestamp.isoformat(), value.value, value.quality.name)
```

```text
[22.0, 28.0]
2025-12-31T00:00:00+00:00 DigitalState(name='Filtered', code=244) BAD
2025-12-31T06:00:00+00:00 1 GOOD
2025-12-31T12:00:00+00:00 DigitalState(name='Filtered', code=244) BAD
2025-12-31T18:00:00+00:00 1 GOOD
```

- 式の構文の誤りは、1 つのタグ名の呼び出しでは `PointDataError`、一括取得では `PointError` になる
- 疑似 AF SDK が評価できる式の範囲は [疑似 AF SDK の README の「フィルター式」](../fakes/afsdk/README.md#フィルター式filterexpression) を参照（本物の AF SDK は Performance Equation のすべての構文を受け付ける）

## サマリー

期間全体のサマリーは `summary`、一定間隔の区間ごとのサマリーは `summaries` で取得する。種別は `SummaryType` の集合で指定し、結果は種別ごとの値の列になる。

```python
from afsdk_wrapper.core import SummaryType

result = client.summary("Plant.Flow", "*-1d", "*", {SummaryType.AVERAGE, SummaryType.MAXIMUM})
for summary_type in sorted(result.summaries, key=lambda member: member.name):
    (value,) = result.summaries[summary_type]
    print(summary_type.name, value.value)

hourly = client.summaries("Plant.Flow", "*-1d", "*", "12h", {SummaryType.AVERAGE})
print([value.value for value in hourly.summaries[SummaryType.AVERAGE]])
```

```text
AVERAGE 21.25
MAXIMUM 28.0
[16.0, 26.5]
```

- 計算方法（時間重み付け・イベント重み付け）は `basis`、戻り値のタイムスタンプは `timestamp` 引数で指定する

## 複数のタグを一括取得する

タグ名の列（`list` / `tuple`）を渡すと、1 回の呼び出しでまとめて取得し、要求した順の結果を返す。PI Point 単位の失敗は例外にならず、その位置に `PointError` が入るため、結果ごとに型で分岐する。

```python
from afsdk_wrapper.core import PointError

results = client.recorded_values(["Plant.Flow", "Plant.Broken", "Plant.Missing"], "*-1d", "*")
for result in results:
    if isinstance(result, PointError):
        print(result.point_name, result.kind.name, result.message)
    else:
        print(result.point_name, len(result.values))
```

```text
Plant.Flow 4
Plant.Broken DATA_ERROR archive is offline
Plant.Missing NOT_FOUND PI Point not found: Plant.Missing
```

## AF の要素・属性を読み取る

AF データベースの要素・属性の階層は `AFClient` で読み取る。`AFClient.connect(system_name, database_name)` で接続し（省略すると既定の PI System・既定の AF データベース）、パスは AF データベースからの相対パスで指定する。要素は `\` で区切り、属性は要素のパスに `|` で続ける。

疑似 AF SDK では、AF の階層を次のように登録する（PI Point データ参照は、前に登録した疑似 PI Server の PI Point を参照する）。

```python
from afsdk_fake.assets import (
    FakeAttribute,
    FakeDatabase,
    FakeElement,
    PIPointReference,
    register_pi_system,
)

pump = FakeElement(
    "Pump01",
    attributes=(
        FakeAttribute("Flow", pi_point=PIPointReference("PIDA01", "Plant.Flow")),
        FakeAttribute("Model", value="P-100"),
    ),
)
area = FakeElement("Area1", elements=(pump,))
register_pi_system("AF01", (FakeDatabase("Plant", elements=(area,)),), default=True)
```

```python
from afsdk_wrapper.adapters.af_client import AFClient

af = AFClient.connect()
print(af.database_path)
for element in af.elements("Area1"):
    print(element.name, element.path)
for attribute in af.attributes("Area1\\Pump01"):
    print(attribute.name, attribute.pi_point)

flow = af.attribute_value("Area1\\Pump01|Flow")
print(flow.value.value if flow.value is not None else None)
```

```text
\\AF01\Plant
Pump01 \\AF01\Plant\Area1\Pump01
Flow Plant.Flow
Model None
28.0
```

- PI Point データ参照の属性の値は、その PI Point のスナップショット（現在値）。`AttributeInfo.pi_point` のタグ名を `PIClient` に渡せば、同じ PI Point の時系列データを取得できる
- 値が `null` の属性では `AttributeValue.value` が `None` になる
- 要素・属性が見つからなければ `AssetNotFoundError`

## 時刻の指定

- タイムゾーン付きの `datetime`、または PI 時刻文字列（`"*"`、`"*-1d"`、`"T+8h"`、`"Y"` など）。文字列の解釈は AF SDK に任せる
- `start` と `end` を両方とも文字列で渡すと、相対指定（`"-1h"` など）は AF SDK の規則どおりもう一方の端からの相対になる
- タイムゾーンのない `datetime` は受け付けない（`InvalidArgumentError`）。現地時刻は `zoneinfo` などでタイムゾーンを付けてから渡す

```python
from zoneinfo import ZoneInfo

from afsdk_wrapper.adapters import InvalidArgumentError

jst = ZoneInfo("Asia/Tokyo")
morning = client.recorded_values(
    "Plant.Flow", datetime(2025, 12, 31, 9, tzinfo=jst), datetime(2025, 12, 31, 18, tzinfo=jst)
)
print([value.timestamp.astimezone(jst).hour for value in morning.values])

try:
    client.recorded_values("Plant.Flow", datetime(2025, 12, 31), "*")
except InvalidArgumentError as error:
    print("InvalidArgumentError:", error)
```

```text
[9, 15]
InvalidArgumentError: datetime must be timezone-aware
```

## エラー処理

ラッパーの例外はすべて `AfsdkWrapperError` の派生で、AF SDK・.NET の例外は変換して送出する。1 つのタグ名を渡した呼び出しでは、PI Point 単位の失敗も例外になる。

```python
from afsdk_wrapper.adapters import PointDataError, PointNotFoundError

for tag in ("Plant.Missing", "Plant.Broken"):
    try:
        client.recorded_values(tag, "*-1d", "*")
    except PointNotFoundError as error:
        print("PointNotFoundError:", error)
    except PointDataError as error:
        print("PointDataError:", error)
```

```text
PointNotFoundError: Plant.Missing
PointDataError: archive is offline
```

例外の一覧と送出される条件は [adapters の README の「例外」](../src/afsdk_wrapper/adapters/README.md#例外) を参照。
