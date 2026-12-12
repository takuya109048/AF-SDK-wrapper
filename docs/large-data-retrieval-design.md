# 大規模データ取得の要件・設計書

莫大なデータ点数（数千万〜数十億点、多タグ一括取得または単一高頻度タグの超長期取得）を、OOM・サーバー上限超過・タイムアウトを回避しながら最高効率で取得するための要件と設計方針。

> 本書は開発者向けの要件・設計文書（未実装の計画を含む）であり、リリースの zip には同梱しない。実装済みの公開 API とデータ型は [docs/api.md](api.md)・[docs/data-types.md](data-types.md)、C# ブリッジの現行契約は [docs/csharp-bridge-design.md](csharp-bridge-design.md) を参照。

## 1. 背景と 4 つのボトルネック

v0.5.0 時点では、列指向 API（`PointColumns`）とオプション C# ブリッジ DLL（`ColumnExtractor.ExtractColumns`）により、単一呼び出し・数十万点規模での Python ⇄ .NET 境界およびオブジェクト生成コストを大きく削減した。一方、莫大なデータ点数では次の 4 つの壁が律速・失敗要因となる。

1. **PI Data Archive 側の制約・タイムアウト**
   - `ArcMaxCollect`（PI 3.4.380 以降の既定は 1,500,000 件）を 1 回の取得が超えると、`PIException`（`[-11091] Event collection exceeded the maximum allowed`）で失敗する。
   - 現行の `PIClient` は `PIPagingConfiguration(PIPageType.TagCount, page_size)`（既定 1000 タグ）固定のため、1 タグあたりのイベント数が多い場合に 1 ページの構築がタイムアウト（既定 60 秒）しやすい。
   - PI Data Archive には同時バルククエリ数の上限があり、無制限な並列要求はサーバー負荷とリトライ増加を招く。
2. **クライアントメモリ（OOM）**
   - `PIPointList` の複数値取得は遅延評価の `IEnumerable<AFValues>` を返すが、現行の `PIClient` は全タグの結果を一度にメモリ上へ実体化してから `tuple` で返す。
   - `PointColumns` は 1 点あたり `18 bytes`（`i64` + `f64` + `u8` + `u8`）であり、5 億点では最終配列だけで約 9 GB、.NET ヒープや一時コピーを含めると数十 GB に達する。
3. **I/O 並列性の欠如とタグ解決の反復**
   - 単一ストリームの直列呼び出しではサーバー側アーカイブ処理のスループット上限に張り付く。
   - 期間を分割して `PIClient` を繰り返し呼ぶと、チャンクごとに `PIPoint.FindPIPoints` と `PIPointList` 構築が再実行される。
4. **.NET ⇄ Python ⇄ Rust 間の余分なコピーと O(T) 往復**
   - 現行 `ColumnExtractor.ExtractColumns` は `long[]` / `double[]` を確保した後に `byte[]` を新規確保して `Buffer.BlockCopy` するため、.NET の Large Object Heap（85 KB 超）を二重消費する。
   - 現行 `adapters/bridge.py` の `_as_buffer` は `isinstance(raw, collections.abc.Buffer)` で分岐しており、pythonnet の `Byte[]` が `False` と判定されると `bytes(raw)` の O(N) 反復へ落ちるリスクがある。
   - 現行の一括列指向取得はタグ数 T に対して O(T) 回ブリッジ・Rust 境界を往復する。また、C# 側で検証済みの配列を Rust の `point_columns_from_le_bytes` でもう一度コピー・検証している。

## 2. AF SDK 公式仕様に基づく前提（一次情報）

設計は [AVEVA PI AF SDK 公式ドキュメント](https://docs.aveva.com/bundle/af-sdk/page/html/af-sdk-overview.htm) の以下の仕様を前提とする。

- **バルク呼び出しとバックグラウンド先読み**（[List / Bulk Data Methods Overview](https://docs.aveva.com/bundle/af-sdk/page/html/bulk-data-methods-overview.htm)、[PIPointList.RecordedValues](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPointList_RecordedValues.htm)）
  - `PIPointList` の複数値取得は `IEnumerable<AFValues>` を返し、現在のページが到着すると AF SDK がバックグラウンドで自動的に次ページを先読みする。
  - 返却された `IEnumerable<AFValues>` は **1 回限りしか反復できない**（反復に伴い内部データ構造が解放される）。
  - 複数 PI Data Archive を含むリストではサーバーごとに並列バルク RPC を発行するが、単一サーバー内では 1 つのバルク RPC ストリームとなる。
- **`PIPageType` とページ分割の制約**（[PIPageType](https://docs.aveva.com/bundle/af-sdk/page/html/T_OSIsoft_AF_PI_PIPageType.htm)）
  - `TagCount = 0`（タグ数単位）と `EventCount = 2`（イベント数単位）がある。
  - **`EventCount` を指定しても、PI Data Archive は 1 タグ分のイベントを複数ページに分割しない**（常にそのタグの全イベントを集め終えてからページを返す）。したがって、単一タグが `ArcMaxCollect` を超える場合はページング設定だけでは回避できず、時間窓分割または `maxCount` によるカーソル分割が必須となる。
- **`PIPagingConfiguration` の状態とエラー処理**（[PIPagingConfiguration Properties](https://docs.aveva.com/bundle/af-sdk/page/html/Properties_T_OSIsoft_AF_PI_PIPagingConfiguration.htm)）
  - 主なプロパティは `PageType`・`PageSize`・`OperationTimeoutOverride`（ページ単位のサーバータイムアウト上書き）・`KeepAliveTimeout`・`BulkPayloadPercentThreshold`・`MaximumRetries`（同時バルククエリ上限超過時の最大リトライ回数、既定 5）・`Error`。
  - バルク取得で操作全体が失敗すると `OperationCanceledException` が送出され、**真の例外は `pagingConfig.Error` に格納される**（複数例外時は `AggregateException`）。このため `PIPagingConfiguration` はクライアント全体で使い回さず、**呼び出しごとに新しく生成する**必要がある。
- **サーバー側でのデータ点数削減 API**
  - `PIPoint.PlotValues(timeRange, intervals)` / `PIPointList.PlotValues(timeRange, intervals, pagingConfig)`（[PIPoint.PlotValues](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_PlotValues.htm)、[PIPointList.PlotValues](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPointList_PlotValues.htm)）: 各区間（代表的には描画ピクセル幅）から最大 5 点（先頭・末尾・最大・最小・例外点最大 1 件）を返す。こちらも単一呼び出しでは `ArcMaxCollect` の制約を受ける。
  - 既存の `Summaries` / `InterpolatedValues` / `filterExpression` もサーバー側で点数を絞る手段として併用する。
- **接続設定**（[PIConnectionInfo.OperationTimeOut](https://docs.aveva.com/bundle/af-sdk/page/html/P_OSIsoft_AF_PI_PIConnectionInfo_OperationTimeOut.htm)、[AFConnectionPreference](https://docs.aveva.com/bundle/af-sdk/page/html/T_OSIsoft_AF_AFConnectionPreference.htm)）
  - サーバー単位の操作タイムアウトは `PIConnectionInfo.OperationTimeOut`（最小 1 秒）。PI Collective への接続優先度は `AFConnectionPreference`（`PreferPrimary = 0` / `RequirePrimary = 1` / `Any = 2`）で指定する（セカンダリ優先は Collective メンバーの Priority 設定と `Any` の組み合わせで運用する）。

## 3. 目標アーキテクチャ（5 層パイプライン）

外部依存ゼロ（`core` は Python 標準の Buffer Protocol / `memoryview` のみで NumPy / Arrow / Polars 等へゼロコピー連携）と Rust 優先の原則を維持しつつ、大規模取得を次の 5 層で構成する。

```text
PI Data Archive
  │  層 1: 用途に応じた点数削減（PlotValues / Summaries / InterpolatedValues / filterExpression）
  │  層 2: 有界並列 × 時間窓 / maxCount カーソル分割 × PIPagingConfiguration (EventCount / TagCount)
  ▼
adapters / オプション C# ブリッジ（.NET I/O + 並列制御 + 1 パス抽出）
  │  層 3: 有界キューによる I/O・変換オーバーラップ / コピー削減 / 複数タグ CSR 一括パック
  ▼
core（Rust: afsdk-core / afsdk-python）
  │  層 4: 時間窓分割計画・境界重複除去・チャンク結合・CSR デコード（すべて純粋処理）
  ▼
利用者（ストリーミング yield → メモリ使用量 O(チャンクサイズ) 一定）
  │  層 5: memoryview 経由で下流（PyArrow / Polars ParquetWriter 等）へ逐次書き出し・チェックポイント再開
```

## 4. 要件一覧と各層への割り当て

各ディレクトリの詳細な実装方針はそれぞれの README に分散し、本書では層をまたぐ要件と責務境界を定める。

### 4.1 層 1: データ点数そのものの削減
- **要件 R1（`PlotValues` 対応）**: トレンド描画など生データ全件が不要な用途向けに、`PIPoint` / `PIPointList.PlotValues` の単一・一括・列指向取得を将来追加する（`intervals <= 0` は `InvalidArgumentError`）。

### 4.2 層 2: サーバー制約回避・ストリーミング・並列取得
- **要件 R2（柔軟なページング設定と安全なエラー処理）**:
  - `PIPageType`（`TagCount` / `EventCount`）、`page_size`、`operation_timeout`（`OperationTimeoutOverride`）を指定できるようにする。
  - `PIPagingConfiguration` は呼び出しごとに生成し、`OperationCanceledException` 捕捉時は `config.Error` を取り出してドメイン例外へ変換する。
- **要件 R3（遅延ストリーミング API）**:
  - `IEnumerable<AFValues>` を全件メモリに溜め込まず、チャンク（またはタグ）単位で逐次返すイテレータ API（例: `iter_recorded_values_columns` / `iter_interpolated_values_columns`）を提供する。
  - これにより、総点数が RAM を超える規模でもピークメモリを O(チャンクサイズ) に抑える。
  - 注意: 遅延イテレータは AF SDK の到着順に返す（要求順の並べ替えは全件保持が必要なため行わない。欠損タグの通知方法は設計時に明示する）。
- **要件 R4（`ArcMaxCollect` 回避の自動チャンク分割）**:
  - **時間窓分割**: 期間を一定幅の連続区間に分割し、各窓で取得する。窓同士は独立しているため並列実行できる。
  - **`maxCount` カーソルページング**: 単一タグ・単一窓で `maxCount` 件に達した（または `[-11091]` で失敗した）場合、前回末尾のタイムスタンプから継続取得する。**同一タイムスタンプのイベントが複数存在する境界でも重複・欠落が起きないよう、末尾タイムスタンプと一致する件数を数えて次ページ先頭からスキップする**。
  - 窓境界の結合・重複除去・カーソル進行判定（全件同一タイムスタンプで進まない場合のエラー検出を含む）は純粋ロジックとして Rust（`afsdk-core`）に実装する。
- **要件 R5（`PIPoint` / `PIPointList` の事前解決と再利用）**:
  - 同一タグ群に対して複数時間窓・複数クエリを発行する際に、毎回の `PIPoint.FindPIPoints` と `PIPointList` 構築を省く事前解決ハンドル（または明示的なキャッシュ）を提供する。
- **要件 R6（有界並列取得とパイプライン化）**:
  - タグ群のバケット分割または時間窓分割を、並列度上限付き（例: 既定 4〜8、設定可能）で実行する。
  - 本番 PI Data Archive の RPC スレッド枯渇や同時バルククエリ上限超過を避けるため、無制限並列を禁止し、有界キューによるバックプレッシャーで I/O と変換・消費をオーバーラップさせる。
  - Python GIL や pythonnet のスレッド制約を避けるため、実機での高並列 I/O＋抽出はオプション C# ブリッジ側（`.NET` の `Task` / `SemaphoreSlim` / 有界キュー）に閉じる設計を優先する。

### 4.3 層 3〜4: C# ブリッジ ⇄ Python ⇄ Rust 境界の最適化
- **要件 R7（`bridge.py` のゼロコピー受け渡し安全化・実装済み）**:
  - `isinstance(raw, collections.abc.Buffer)` に依存せず、`point_columns_from_buffers`（`PyObject_GetBuffer(..., PyBUF_SIMPLE)`）を直接試し、Buffer Protocol 非対応（`TypeError`）の `Iterable[int]` のみ `bytes(raw)` へフォールバックする。
- **要件 R8（C# ブリッジのコピー・LOH 圧迫削減）**:
  - 実機検証（§7）の結果を踏まえ、`pythonnet 3` が `long[]` / `double[]` を Buffer Protocol で直接渡せる場合は `byte[]` への `Buffer.BlockCopy`（LOH 二重確保）を廃止する。あるいは Rust / Python 側で確保した連続バッファへ `Marshal.Copy` で直接書き込む 1 コピー経路を検討する。
  - ストリーミング抽出時は作業配列を再利用し、LOH の GC 停止を抑える。
- **要件 R9（複数タグ一括パック：CSR 結合形式）**:
  - 多タグ一括取得でタグ数 T に比例する境界往復 O(T) を O(1) にするため、1 ページ分の複数タグを結合配列（`point_names`, `offsets: i64[]`, `timestamps_us`, `values`, `qualities`, `flags`, エラー一覧）として一括転送し、Rust 側で検証・分割または結合型のまま返す経路を検討する。
- **要件 R10（Rust 側でのチャンク結合・境界処理・メモリ密度）**:
  - 複数チャンクの `PointColumns` を 1 本の連続配列へ高速結合する関数（`concat_point_columns` 等）を Rust に実装する。
  - 必要に応じて、超大規模数値データ向けに `float32` 値列や `quality`（2 bit）+ `flags`（3 bit）の 1 バイトパック表現を追加検討する（現行 `PointColumns` との互換は維持する）。

### 4.4 層 5: 出力・永続化とチェックポイント再開
- **要件 R11（外部依存ゼロの維持と下流連携）**:
  - `afsdk-wrapper` 本体に `pyarrow` / `polars` / `numpy` の必須依存は追加しない。
  - ストリーミング API が返す `PointColumns` の `memoryview` をそのまま下流（例: `pyarrow.parquet.ParquetWriter`）へ逐次書き出す利用パターンと、チャンク単位のチェックポイント（`tag`・取得済み最終タイムスタンプ）による途中再開のレシピを利用者向け文書に整備する。

### 4.5 Step 5: 残りの複数値取得メソッドへの展開

Step 2〜4 の手段（列指向・遅延ストリーミング・分割取得・CSR 一括転送・有界並列）は `RecordedValues` / `InterpolatedValues` / `PlotValues` だけに入っている。同じ手段を、結果の件数が大きくなりうる残りの複数値取得（`Summaries` / `Summary` / `RecordedValuesByCount` / `InterpolatedValuesByCount` / `InterpolatedValuesAtTimes`）にも入れる。分割しても分割しない呼び出しと同じ結果になることを保証できる場合だけ分割を提供し、保証できない組み合わせは `InvalidArgumentError` にする。

- **要件 R12（区間ごとのサマリー: `Summaries`）**:
  - 列指向の結果型 `PointSummaryColumns`（サマリー種別ごとの `PointColumns`）を core（Rust）に追加し、`summaries_columns` / `iter_summaries_columns` で返す。複数チャンクの結合（種別ごとの `concat_point_columns`）も Rust で行う。
  - 時間窓分割（`window`）は区間の境界と窓の境界をそろえるため、`duration` を非ゼロの `timedelta` とし、`window` を `abs(duration)` の整数倍、時間の向きを `duration` の符号と一致させる（正の `duration` は `start <= end`、負の `duration` は `start >= end`）。[PIPointList.Summaries](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPointList_Summaries.htm) は正の間隔を早い方の端から、負の間隔を遅い方の端から刻むため、この条件で各窓の区間は分割しない呼び出しの区間と一致する。区間は重ならないため、タイムスタンプによる重複除去は行わずに窓の順に結合する（`TimestampCalculation.AUTO` の `Minimum` / `Maximum` は実際のイベント時刻を返し、隣り合う区間で同じ時刻になりうるため、時刻で重複除去すると正しい結果を捨てる）。
  - イベント重み付け（`EVENT_WEIGHTED` 系）は、[AFCalculationBasis](https://docs.aveva.com/bundle/af-sdk/page/html/T_OSIsoft_AF_Data_AFCalculationBasis.htm) のとおり区間が 1 つだけの呼び出しで両端のイベントを含める規則が変わる。各窓に 2 区間以上を含めるため、`window >= 2 * abs(duration)` を要求し、最後の窓が 2 区間未満になる場合は直前の窓に結合する（これらの条件の検査と最後の窓の最小幅の計算は Rust の `check_summary_window`、窓の計画は Rust の `plan_time_windows` に最後の窓の最小幅を指定して行う）。
- **要件 R13（期間全体のサマリー: `Summary`）**:
  - 一括版の `summary` は、PI Point ごとに `PIPoint.Summary` を呼ぶ現行の実装をやめ、[PIPointList.Summary](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPointList_Summary.htm)（`PIPagingConfiguration` 付きの 1 回のバルク呼び出し）に置き換える。
  - `summary_columns` / `iter_summary_columns`（結果は `PointSummaryColumns`。各種別の列は 1 件）を追加し、多数のタグを遅延ストリーミング・CSR 一括転送・有界並列で取得できるようにする。
- **要件 R14（件数指定の記録値: `RecordedValuesByCount`）**:
  - `recorded_values_by_count_columns` / `iter_recorded_values_by_count_columns` を追加する。
  - `chunk_max_count` を指定すると、1 回の要求を `chunk_max_count` 件以下に制限し、前回末尾のタイムスタンプから `RecordedValuesByCount` を繰り返して合計 `count` 件まで取得する（境界の重複除去は Step 2 の `advance_chunk_cursor`）。末尾のタイムスタンプから再開するため `boundary=BoundaryType.INSIDE` に限り、`include_filtered=True` とは併用できない（`includeFilteredValues` は連続して除かれた値の先頭だけを返すため、要求をまたぐと分割しない呼び出しと結果が変わる）。
- **要件 R15（件数指定の内挿値: `InterpolatedValuesByCount`）**:
  - `interpolated_values_by_count_columns` / `iter_interpolated_values_by_count_columns` を追加する（列指向・遅延ストリーミング・CSR 一括転送・有界並列）。
  - 時間の分割は提供しない。等間隔の時刻は AF SDK が `timeRange` と件数から計算するため、部分範囲に分けた要求の時刻が分割しない要求の時刻と一致する保証がない。時間の分割が必要な場合は、`interpolated_values_columns` の `window` を使う。
- **要件 R16（指定時刻の内挿値: `InterpolatedValuesAtTimes`）**:
  - `interpolated_values_at_times_columns` / `iter_interpolated_values_at_times_columns` を追加する。
  - `chunk_size` を指定すると、時刻の列を `chunk_size` 件ずつに分けて要求する（時刻は明示的なため結合だけで分割しない要求と同じ結果になる）。[InterpolatedValuesAtTimes](https://docs.aveva.com/bundle/af-sdk/page/html/M_OSIsoft_AF_PI_PIPoint_InterpolatedValuesAtTimes.htm) は単調でない時刻の列を `ArgumentException` にするため、分割する前に列全体が単調（同じ時刻の連続は許す）であることを検査する（検査は Rust）。`include_filtered=True` とは併用できない（R14 と同じ理由）。
- **要件 R17（C# ブリッジ）**:
  - `ParallelBatchFetcher` に `Summaries` / `Summary` / `RecordedValuesByCount` / `InterpolatedValuesByCount` / `InterpolatedValuesAtTimes` の有界並列取得を追加し、`ColumnExtractor` に `Summaries` / `Summary` の結果の CSR 一括パックを追加する。
  - サマリーの結果は 1 タグにつき種別の数だけの CSR エントリーとして転送し、`BatchColumnPackResult` にエントリーごとのサマリー種別（`AFSummaryTypes` の値）を加える。既存のエントリー（記録値など）では空にする。
  - 追加したメソッドがない旧版の DLL では、該当するメソッドだけ直列の経路へ透過的にフォールバックする。
- **対象外**: 1 タグにつき 1 値を返す取得（`CurrentValue` / `RecordedValue` / `InterpolatedValue`）と AF の属性の値。結果の件数はタグ数に比例するだけで、すでに 1 回の一括呼び出し（`AFListResults`）で取得しており、ページング・時間の分割の対象にならないため。

### 4.6 各ディレクトリの README との対応

| 層 | 担当ディレクトリ | 参照先 |
| --- | --- | --- |
| adapters（I/O・ページング・ストリーミング・タグ再利用） | `src/afsdk_wrapper/adapters/` | [adapters README](../src/afsdk_wrapper/adapters/README.md) |
| core（純粋関数の仕様・公開窓口） | `src/afsdk_wrapper/core/` | [core README](../src/afsdk_wrapper/core/README.md) |
| Rust 実装（チャンク計画・重複除去・結合・CSR デコード） | `crates/afsdk-core/`・`crates/afsdk-python/` | [afsdk-core README](../crates/afsdk-core/README.md) / [afsdk-python README](../crates/afsdk-python/README.md) |
| オプション C# ブリッジ DLL | `bridge/AfsdkWrapper.Bridge/` | [docs/csharp-bridge-design.md](csharp-bridge-design.md) / [bridge README](../bridge/AfsdkWrapper.Bridge/README.md) |
| 疑似 AF SDK（上限・ページング・PlotValues 再現） | `fakes/afsdk/` | [fakes/afsdk README](../fakes/afsdk/README.md) |
| 実機ベンチマーク計測 | `scripts/` | [scripts README](../scripts/README.md) |

## 5. 段階的実装計画

本物の AF SDK が手元にないため、実機計測で律速を確かめながら以下の段階で進める（Step 1〜4 で `RecordedValues` / `InterpolatedValues` / `PlotValues` を対象にし、Step 5 で残りの複数値取得に広げる）。各段階は機能追加の原則どおり「疑似 AF SDK（必要時）」と「core / adapters / bridge」を小さく分割した PR で実装し、Rust 処理は移行前・Python 実装と処理時間を比較して PR 本文に記載する。

| 段階 | 主な内容 | 対象要件 | 完了条件・検証観点 |
| --- | --- | --- | --- |
| **Step 1: 実機計測の拡張**（ツール・安全化は実装済み、実機計測待ち） | `scripts/benchmark_afsdk.py` を複数タグ・`PIPageType.EventCount`・`long[]`/`double[]` vs `byte[]` 転送コスト計測・ブリッジ出力等価性検証に対応。`bridge.py` の `PyObject_GetBuffer` 直接受け渡し安全化 | R7, §7 | 本物環境で PI I/O・境界転送・Rust 組み立ての比率と、.NET 配列 Buffer Protocol の実挙動を確定する |
| **Step 2: 定数メモリ化と `ArcMaxCollect` 回避**（実装済み） | `PIPagingConfiguration` 柔軟化（`EventCount`・`OperationTimeoutOverride`・呼び出しごとの生成と `Error` 抽出）、`PIPoint` 事前解決ハンドル（`ResolvedPoints`）、遅延ストリーミング API（`iter_recorded_values_columns` / `iter_interpolated_values_columns`）、時間窓 / `chunk_max_count` チャンク分割（境界重複除去・結合は Rust） | R2, R3, R4, R5, R10 | 疑似 AF SDK（`ArcMaxCollect` 模擬含む）で欠落・重複ゼロと定数メモリ動作を検証。境界重複除去・チャンク結合の Rust 速度を Python 版と比較 |
| **Step 3: C# ブリッジ高度化**（コード実装済み、実機計測待ち） | SOH 作業配列による LOH 二重確保削減と `CopyTo`（`Marshal.Copy`）、複数タグ CSR 一括パック（Rust `point_columns_batch_from_buffers` + C# `BatchColumnReader`）、C# 側有界並列取得＋有界キュー＋厳密時間窓順パイプライン（`ParallelBatchFetcher` + `PIClient` `max_concurrency`） | R6, R8, R9 | スタブ C# テスト＋疑似統合テストで動作・LOH 削減・並列化を確認済み（実機計測は本物環境で実施） |
| **Step 4: 点数削減 API と出力ガイド**（実装済み） | `PlotValues` 対応（疑似 AF SDK + adapters: `plot_values` / `plot_values_columns` / `iter_plot_values_columns`）、ストリーミング→Parquet 書き出し・チェックポイント再開の使い方ガイド整備 | R1, R11 | 疑似 AF SDK と `tests/docs/test_usage_guide.py` で仕様と例を検証 |
| **Step 5: 残りの複数値取得への展開**（実装済み） | 疑似 AF SDK に `PIPointList.Summary` を追加（PR 1）。core に `PointSummaryColumns`・サマリー列の結合・サマリーの値の部品と CSR バッチからの組み立て・サマリーの時間窓分割の条件の検査・時間窓の最後の窓の結合・時刻の列の単調性検査、adapters に `summaries_columns` / `summary_columns` / `recorded_values_by_count_columns` / `interpolated_values_by_count_columns` / `interpolated_values_at_times_columns` とそれぞれの `iter_*`、`summary` の一括版の `PIPointList.Summary` 化、C# ブリッジに対応する並列取得・サマリーの CSR 一括パックを追加（PR 2） | R12〜R17 | 疑似 AF SDK で分割・並列の結果が分割しない呼び出しと一致することを検証。追加する Rust の処理と列指向の取得の処理時間を、Python 実装・既存のメソッドと比較する |

## 6. シナリオ別の推奨取得方針

| シナリオ | 規模感の例 | 推奨する組み合わせ |
| --- | --- | --- |
| 多タグ × 短期 | 10,000 タグ × 1 日（数千万点） | `PIPointList` + `PIPageType.EventCount` + 遅延ストリーミング + タグバケット有界並列 + 複数タグ一括パック |
| 少タグ × 超長期（高頻度） | 10 タグ × 3 年・1 秒周期（約 10 億点） | `PIPoint` 事前解決 + 粗い時間窓並列 + 窓内 `maxCount` カーソルページング（Rust 重複除去）+ Parquet 逐次書き出し |
| 多タグ × 超長期 | 1,000 タグ × 1 年（数十億点） | タグバケット × 時間窓の 2 次元チャンクを有界並列キューで処理 + チェックポイント再開 + Parquet 逐次書き出し |
| 可視化・集計 | 任意 | 生データ全件を避け、`PlotValues` / `Summaries` / `interpolated_values_columns` + `filter_expression` を優先 |
| 長期間の集計 | 1,000 タグ × 1 年・1 分間隔のサマリー（数億区間） | `iter_summaries_columns` + `window` + `max_concurrency`（C# ブリッジ）+ Parquet 逐次書き出し |
| 多数のタグの期間集計・指定時刻の値 | 10 万タグ × 期間全体のサマリー、または数十万時刻の内挿値 | `iter_summary_columns` / `iter_interpolated_values_at_times_columns`（`chunk_size`）+ `PIPageType.TagCount` + `max_concurrency` |

## 7. 本物 AF SDK 環境で検証が必要な事項（未検証）

開発・CI 環境には本物の PI Data Archive・`OSIsoft.AFSDK.dll`・`pythonnet 3` が存在しないため、実装の最適化判断にあたって以下を実機で確認する。

1. `pythonnet 3` における `.NET` 配列（`byte[]`・`long[]`・`double[]`）の Python Buffer Protocol 実装状況（`PyObject_GetBuffer(..., PyBUF_SIMPLE)` がゼロコピーで成功するか、`isinstance(arr, collections.abc.Buffer)` の真偽、および `bytes(arr)` との速度差）
2. 対象 PI Data Archive の実効 `ArcMaxCollect` 設定値、`PIPageType.EventCount` / `TagCount` ごとの最適な `PageSize`、およびサーバー負荷とスループットのバランスが取れる並列度上限（`MaximumRetries` 発動の有無を含む）
3. `OperationCanceledException` 発生時に `pythonnet 3` 経由で `pagingConfig.Error`（および `AggregateException.InnerExceptions`）から `PIException` を確実に取得できること
4. `PIPointList` の結果反復と C# ブリッジのバックグラウンド有界並列を組み合わせた際のスレッド安全性と `PIPoint` 再利用時のキャッシュ挙動
