# 使い方ガイド

`afsdk-wrapper` で PI Data Archive のデータを読み取る手順を、例を使って説明する。メソッドの引数・戻り値・例外の一覧（仕様）は [公開 API](api.md)、データ型は [データ型](data-types.md) を参照。

本ガイドの Python の例は、「本番環境のみ」と書いたものを除いて、上から順にリポジトリの疑似 AF SDK（`fakes/afsdk/`）で実行され、直後の出力例と一致することをテスト（`tests/docs/test_usage_guide.py`）で確認している。

## 必要なもの

- Windows と、AF SDK（`OSIsoft.AFSDK`）が入った PI AF Client
- Python 3.12 以上
- Rust ツールチェーン（ソースからのビルドに必要。計算処理の一部を Rust の拡張モジュールで実装しているため）

## インストール

PyPI には公開していない。[GitHub Releases](https://github.com/takuya109048/AF-SDK-wrapper/releases) の `afsdk-wrapper-vX.Y.Z-win_amd64.zip` を展開し、wheel を仮想環境にインストールする。`afsdk` の extras で pythonnet が入る（wheel は Python 3.12 以上で共通）。

zip には次のものが入っている。フォルダー構成はリポジトリと同じで、文書の間のリンクは展開したフォルダーの中で開ける。開発者向けの文書（設計・実装方針、疑似 AF SDK、テストデータなど）は zip に入れない（リポジトリの `CONTRIBUTING.md` から辿る）。

| パス | 内容 |
| --- | --- |
| `afsdk_wrapper-X.Y.Z-cp312-abi3-win_amd64.whl` | ライブラリ本体（Rust の拡張モジュールを含む） |
| `README.md`・`RELEASE_NOTES.md` | 概要とリリースノート |
| `docs/usage.md` | 本ガイド |
| `docs/api.md`・`docs/data-types.md` | 公開 API（`PIClient`・`AFClient`・例外）とデータ型の仕様 |
| `bridge/AfsdkWrapper.Bridge/` | オプションの C# ブリッジ DLL のソースとビルドスクリプト（[C# ブリッジ DLL で高速化する](#c-ブリッジ-dll-で高速化する任意)） |
| `docs/csharp-bridge-design.md` | C# ブリッジの設計書 |
| `scripts/benchmark_afsdk.py`・`scripts/README.md` | 本物の AF SDK での処理時間の内訳を計測するスクリプト（[本物の AF SDK で処理時間を計測する](#本物の-af-sdk-で処理時間を計測する)） |

```bash
python -m venv .venv
```

```bash
.venv\Scripts\activate
```

```bash
python -m pip install "afsdk_wrapper-0.7.0-cp312-abi3-win_amd64.whl[afsdk]"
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
- 一括取得のページング設定は `PIClient.connect("PIDA01", page_size=1000, page_type=PageType.EVENT_COUNT, operation_timeout=timedelta(seconds=60))` のように指定できる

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
- 疑似 AF SDK が評価できる式の範囲は、リポジトリの `fakes/afsdk/README.md` の「フィルター式」を参照（本物の AF SDK は Performance Equation のすべての構文を受け付ける）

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

## 大量の値を列指向で取得する

値の数が多い場合は、`recorded_values_columns` / `interpolated_values_columns` で列指向の `PointColumns` を取得する。1 値ごとに `PIValue` を作らず、時刻・値・品質・フラグを 4 本の連続した配列として持つため、組み立てと集計が速い。各列は読み取り専用の `memoryview` で、NumPy などにコピーせずに渡せる（`numpy.asarray(columns.values)` など）。引数は `recorded_values` / `interpolated_values` と同じ。

```python
from afsdk_wrapper.core import COLUMN_FLAG_NUMERIC, COLUMN_QUALITY_GOOD

columns = client.recorded_values_columns("Plant.Valve", "*-1d", "*")
print(columns.point_name, len(columns))
print(columns.timestamps_us.format, columns.values.format, columns.qualities.format)
print(datetime.fromtimestamp(columns.timestamps_us[0] / 1_000_000, UTC).isoformat())
print(list(columns.values))
print(list(columns.qualities), list(columns.flags))

good = [
    value
    for value, quality, flags in zip(columns.values, columns.qualities, columns.flags)
    if quality == COLUMN_QUALITY_GOOD and flags & COLUMN_FLAG_NUMERIC
]
print(good)
```

```text
Plant.Valve 4
q d B
2025-12-31T00:00:00+00:00
[0.0, 1.0, nan, 1.0]
[2, 2, 0, 2] [4, 4, 0, 4]
[0.0, 1.0, 1.0]
```

- `timestamps_us` は UTC の 1970-01-01 からのマイクロ秒（`int64`）、`values` は数値（`float64`）。デジタルステートや文字列などの数値でない値は `NaN` になり、その値自体は持たない（必要な場合は `recorded_values` を使う）
- `qualities` は `COLUMN_QUALITY_BAD`（0）/ `COLUMN_QUALITY_QUESTIONABLE`（1）/ `COLUMN_QUALITY_GOOD`（2）、`flags` は `COLUMN_FLAG_SUBSTITUTED`（1）/ `COLUMN_FLAG_ANNOTATED`（2）/ `COLUMN_FLAG_NUMERIC`（4、数値を持つ）のビット和。詳細は [データ型](data-types.md) の `PointColumns` を参照
- タグ名の列を渡した場合は、ほかの一括取得と同じく要求した順の結果を返し、PI Point 単位の失敗は `PointError` になる

```python
for result in client.interpolated_values_columns(
    ["Plant.Flow", "Plant.Missing"], "*-1d", "*", "12h"
):
    if isinstance(result, PointError):
        print(result.point_name, result.kind.name)
    else:
        print(result.point_name, list(result.values))
```

```text
Plant.Flow [10.0, 22.0, 28.0]
Plant.Missing NOT_FOUND
```

## 事前解決・遅延ストリーミング・チャンク分割で大規模データを取得する

データ点数が非常に多い場合は、`resolve_points` でタグを一度だけ解決し、`iter_recorded_values_columns` / `iter_interpolated_values_columns` でチャンク単位に逐次取得する。全件をメモリに溜め込まず、`window`（時間窓分割）や `chunk_max_count`（`maxCount` カーソルページング）で PI Data Archive の `ArcMaxCollect` 上限も回避できる（境界の重複は自動で除去される）。

```python
from afsdk_wrapper.core import PageType

resolved = client.resolve_points(["Plant.Flow", "Plant.Valve", "Plant.Missing"])
print(resolved.found_tags, resolved.missing_tags)

for chunk in client.iter_recorded_values_columns(
    resolved,
    "*-1d",
    "*",
    window=timedelta(hours=12),
    chunk_max_count=2,
    page_type=PageType.EVENT_COUNT,
    page_size=100_000,
):
    if isinstance(chunk, PointError):
        print(chunk.point_name, chunk.kind.name)
    else:
        print(chunk.point_name, len(chunk), list(chunk.values))
```

```text
('Plant.Flow', 'Plant.Valve') ('Plant.Missing',)
Plant.Flow 2 [10.0, 16.0]
Plant.Valve 2 [0.0, 1.0]
Plant.Flow 1 [22.0]
Plant.Valve 1 [nan]
Plant.Flow 1 [28.0]
Plant.Valve 1 [1.0]
Plant.Missing NOT_FOUND
```

- 遅延イテレータは要求順への並べ替えを行わず到着順に返す。見つからなかったタグは反復の末尾で 1 回ずつ `PointError(kind=NOT_FOUND)` として返る
- 1 本の `PointColumns` に結合して受け取りたい場合は、`recorded_values_columns(..., window=..., chunk_max_count=...)` / `interpolated_values_columns(..., window=...)` を使うか、イテレータから受け取った同一タグのチャンクを `concat_point_columns` で結合する

### サマリー・件数指定・指定時刻の値を列指向で取得する

サマリー（`summaries_columns` / `summary_columns`）、件数指定の値（`recorded_values_by_count_columns` / `interpolated_values_by_count_columns`）、指定時刻の内挿値（`interpolated_values_at_times_columns`）にも、列指向版と `iter_*` 版がある。サマリーの結果は種別ごとの `PointColumns` を持つ `PointSummaryColumns` になる。

```python
summaries = client.summaries_columns(
    resolved,
    day,
    day + timedelta(days=1),
    timedelta(hours=6),
    {SummaryType.AVERAGE, SummaryType.MAXIMUM},
    window=timedelta(hours=12),
)
for result in summaries:
    if isinstance(result, PointError):
        print(result.point_name, result.kind.name)
    else:
        print(result.point_name, list(result.summaries[SummaryType.MAXIMUM].values))

for chunk in client.iter_recorded_values_by_count_columns("Plant.Flow", day, 3, chunk_max_count=2):
    print(list(chunk.values))

times = [day + timedelta(hours=hour) for hour in (3, 9, 15, 21)]
for result in client.interpolated_values_at_times_columns(
    ["Plant.Flow", "Plant.Valve"], times, chunk_size=2
):
    print(result.point_name, list(result.values))
```

```text
Plant.Flow [16.0, 22.0, 28.0, 28.0]
Plant.Valve [0.0, 1.0, nan, 1.0]
Plant.Missing NOT_FOUND
[10.0, 16.0]
[22.0]
Plant.Flow [13.0, 19.0, 25.0, 28.0]
Plant.Valve [0.0, 1.0, nan, 1.0]
```

- `summaries_columns` の `window` は区間の境界と窓の境界をそろえるため、`duration` を `timedelta` とし、`window` を `abs(duration)` の整数倍にする。区間は重ならないため、窓の結果は重複除去をせずに結合する。イベント重み付けの計算方法では `window` を `duration` の 2 倍以上にする
- `recorded_values_by_count_columns` の `chunk_max_count` は 1 回の要求の件数の上限で、合計 `count` 件になるまで前回末尾の時刻から続けて取得する（`boundary=BoundaryType.INSIDE` に限る）
- `interpolated_values_at_times_columns` の `chunk_size` は 1 回の要求の時刻の数で、時刻の列全体が単調（同じ時刻の連続は許す）であることを要求の前に検査する
- 条件と制限の詳細は [公開 API](api.md) の「遅延ストリーミングとチャンク分割」を参照

## 描画向けに点数を絞って取得する（`plot_values`）

トレンドグラフ描画のように生データ全件が不要な用途では、`plot_values` / `plot_values_columns` / `iter_plot_values_columns` を使う。期間を `intervals` 個の区間（代表的には描画ピクセル幅）に分け、各区間から最大 5 点（先頭・末尾・最大・最小・例外点最大 1 件）だけを PI Data Archive 側で抽出して返すため、転送量とメモリを大きく抑えられる。

```python
plot_flow = client.plot_values("Plant.Flow", "*-1d", "*", intervals=1)
print([v.value for v in plot_flow.values])

plot_valve = client.plot_values_columns("Plant.Valve", "*-1d", "*", intervals=1)
print(plot_valve.point_name, len(plot_valve), list(plot_valve.values))
```

```text
[10.0, 28.0]
Plant.Valve 4 [0.0, 1.0, nan, 1.0]
```

## Parquet への逐次書き出しとチェックポイント再開

`afsdk-wrapper` 本体は外部ライブラリ（`pyarrow` / `polars` / `numpy` 等）に依存しない。`iter_recorded_values_columns` が返す `PointColumns` の 4 列（`timestamps_us`・`values`・`qualities`・`flags`）は読み取り専用の 1D `memoryview` として公開されるため、下流の Parquet ライターへコピーせずにそのまま渡せる。

### チャンク単位のチェックポイント再開

長時間のバッチ抽出では、チャンクを書き出し終えるたびに `advance_chunk_cursor` で得た `CursorBoundary`（`timestamp_us` とその時刻で出力済みの件数 `count_at_timestamp`）を JSON などに保存しておくと、中断後に同一時刻イベントの重複・欠落なく再開できる。

```python
import json

from afsdk_wrapper.core import CursorBoundary, advance_chunk_cursor, slice_point_columns

epoch = datetime(1970, 1, 1, tzinfo=UTC)
start_dt = day
end_dt = day + timedelta(days=1)

# 1 回目: 先頭 1 チャンクだけ処理して中断し、チェックポイントを保存する想定
written_values: list[float] = []
checkpoint_json = ""
boundary: CursorBoundary | None = None
for chunk in client.iter_recorded_values_columns("Plant.Flow", start_dt, end_dt, chunk_max_count=2):
    step = advance_chunk_cursor(chunk.timestamps_us, boundary)
    trimmed = slice_point_columns(chunk, step.skip_count)
    written_values.extend(trimmed.values)
    boundary = step.next_boundary
    if boundary is not None:
        checkpoint_json = json.dumps(
            {
                "timestamp_us": boundary.timestamp_us,
                "count_at_timestamp": boundary.count_at_timestamp,
            }
        )
    break  # 1 チャンク目で中断した想定

# 2 回目: 保存したチェックポイントから境界重複を除いて残りを再開する
saved = json.loads(checkpoint_json)
resume_boundary: CursorBoundary | None = CursorBoundary(
    saved["timestamp_us"], saved["count_at_timestamp"]
)
resume_start = epoch + timedelta(microseconds=saved["timestamp_us"])
for chunk in client.iter_recorded_values_columns(
    "Plant.Flow", resume_start, end_dt, chunk_max_count=2
):
    step = advance_chunk_cursor(chunk.timestamps_us, resume_boundary)
    trimmed = slice_point_columns(chunk, step.skip_count)
    resume_boundary = step.next_boundary
    if len(trimmed) > 0:
        written_values.extend(trimmed.values)

print(written_values)
```

```text
[10.0, 16.0, 22.0, 28.0]
```

### PyArrow `ParquetWriter` へのゼロコピー逐次書き出し

`pyarrow` を別途導入した環境では、`pa.py_buffer` と `pa.Array.from_buffers` で `PointColumns` の各 `memoryview` をコピーせずに `RecordBatch` 化し、`ParquetWriter` へ逐次書き出せる（ピークメモリをチャンクサイズ一定に保てる）。

```python
# 本番環境のみ（別途 pip install pyarrow が必要）
import pyarrow as pa
import pyarrow.parquet as pq

from afsdk_wrapper.core import PageType, PointError

schema = pa.schema(
    [
        pa.field("point_name", pa.string()),
        pa.field("timestamp", pa.timestamp("us", tz="UTC")),
        pa.field("value", pa.float64()),
        pa.field("quality", pa.uint8()),
        pa.field("flags", pa.uint8()),
    ]
)

resolved = client.resolve_points(["Plant.Flow", "Plant.Valve"])
with pq.ParquetWriter("pi_export.parquet", schema, compression="zstd") as writer:
    for item in client.iter_recorded_values_columns(
        resolved,
        "*-30d",
        "*",
        window=timedelta(days=1),
        chunk_max_count=500_000,
        page_type=PageType.EVENT_COUNT,
        page_size=200_000,
    ):
        if isinstance(item, PointError):
            print("error:", item.point_name, item.kind.name, item.message)
            continue
        n = len(item)
        batch = pa.RecordBatch.from_arrays(
            [
                pa.array([item.point_name] * n, type=pa.string()),
                pa.Array.from_buffers(
                    pa.timestamp("us", tz="UTC"), n, [None, pa.py_buffer(item.timestamps_us)]
                ),
                pa.Array.from_buffers(pa.float64(), n, [None, pa.py_buffer(item.values)]),
                pa.Array.from_buffers(pa.uint8(), n, [None, pa.py_buffer(item.qualities)]),
                pa.Array.from_buffers(pa.uint8(), n, [None, pa.py_buffer(item.flags)]),
            ],
            schema=schema,
        )
        writer.write_batch(batch)
```

## C# ブリッジ DLL で高速化する（任意）

本物の AF SDK では、`AFValues` から値を 1 つずつ取り出すたびに Python と .NET の間の呼び出しが発生する。オプションの C# ブリッジ DLL（`AfsdkWrapper.Bridge.dll`）を使うと、列指向の取得（`recorded_values_columns` / `recorded_values_by_count_columns` / `interpolated_values_columns` / `interpolated_values_by_count_columns` / `interpolated_values_at_times_columns` / `plot_values_columns` / `summaries_columns` / `summary_columns` およびそれぞれの `iter_*_columns`）で次の高速化が透過的に有効になる。DLL がなくても同じ結果を返す（Python のループと直列実行にフォールバックする）ため、導入は任意。

- **単一・複数タグの CSR 一括転送**: 1 バッチ分の複数タグを .NET 側で CSR 結合配列へパックし、1 回の呼び出しで Rust へ渡す（Buffer Protocol 非対応の環境でも `CopyTo`〔`Marshal.Copy`〕で高速転送する）
- **有界並列取得パイプライン（`max_concurrency`）**: `max_concurrency=4` のように並列度上限（`1..=64`）を指定すると、.NET 側の有界ワーカーと有界キューでタグバケットや時間窓を並列取得しつつ、時間窓順と境界重複除去を維持して逐次返す

1. zip を展開したフォルダーで `bridge\AfsdkWrapper.Bridge\build.ps1` を実行して DLL をビルドする（.NET SDK は不要。Windows に標準で入っている .NET Framework 4.x の `csc.exe` を使う）。手順と `OSIsoft.AFSDK.dll` の場所の指定は [AfsdkWrapper.Bridge の README](../bridge/AfsdkWrapper.Bridge/README.md) を参照
2. 環境変数 `AFSDK_BRIDGE_DLL` に DLL のパスを設定してから `load_afsdk()` を呼ぶと、DLL が読み込まれる。`load_bridge(パス)` で明示的に読み込むこともできる

```python
# 本番環境のみ
from datetime import timedelta

from afsdk_wrapper.adapters import is_bridge_loaded, load_afsdk, load_bridge

load_afsdk()  # AFSDK_BRIDGE_DLL が設定されていれば、ここで DLL を読み込む
if not is_bridge_loaded():
    load_bridge(r"C:\afsdk-wrapper\bridge\AfsdkWrapper.Bridge\bin\Release\AfsdkWrapper.Bridge.dll")
print(is_bridge_loaded())

from afsdk_wrapper.adapters.client import PIClient
from afsdk_wrapper.core import PageType

client = PIClient.connect("PIDA01")
resolved = client.resolve_points(["Plant.Flow", "Plant.Valve"])
for chunk in client.iter_recorded_values_columns(
    resolved,
    "*-30d",
    "*",
    window=timedelta(days=1),
    chunk_max_count=500_000,
    page_type=PageType.EVENT_COUNT,
    page_size=200_000,
    max_concurrency=4,
):
    print(chunk)
```

- DLL が見つからない、または読み込めない場合は例外にならず、`is_bridge_loaded()` が `False` のまま Python のループ・直列実行で取り出す
- 本物の AF SDK での動作と速度は未検証（[C# ブリッジの設計書](csharp-bridge-design.md) の「実機導入前の確認事項」）。導入する場合は、次の計測スクリプトで DLL の有無による処理時間を比べてから使う

## 本物の AF SDK で処理時間を計測する

zip の `scripts/benchmark_afsdk.py` は、本物の AF SDK で `recorded_values` の処理時間を PI Data Archive との通信・.NET からの値の取り出し・Rust での組み立てなどに分けて計測する。`[afsdk]` の extras でインストールした仮想環境で、zip を展開したフォルダーから実行する。

```bash
python scripts/benchmark_afsdk.py --mode real --server PIDA01 --tag Plant.Flow --start "*-7d" --end "*" --repeat 5 --json-out bench_real.json
```

計測項目と結果の読み方は [scripts の README](../scripts/README.md) を参照。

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

例外の一覧と送出される条件は [公開 API の「例外」](api.md#例外) を参照。
