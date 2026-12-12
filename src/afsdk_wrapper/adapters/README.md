# adapters（AF SDK との連携）

AF SDK を呼び出し、結果を [core](../core/README.md) のデータ型に変換する薄い I/O 層。

## 方針

- AF SDK の API は `OSIsoft.AF.*` から import して直接呼び出す。本物（pythonnet 経由）と [疑似 AF SDK](../../../fakes/afsdk/README.md) で import 文と呼び出しコードを同一にする
- .NET の型と Python の型の差（[疑似 AF SDK の「本物との差異」](../../../fakes/afsdk/README.md)）は、両方を受け付ける変換関数に閉じ込める
- adapters には AF SDK（.NET）・pythonnet に触れる処理だけを置く。.NET に触れない処理（時刻の変換・丸め、列挙の対応表、フラグの合成、パス・引数の検査、結果の組み立て、並べ替えなど）は core（Rust 実装）に置く（Rust 優先。移行の状況は [core の README の「Rust 移行」](../core/README.md#rust-移行)）
- 対象の機能は疑似 AF SDK の対象範囲（PI タグ検索・生データ・内挿値・サマリー・一括取得の読み取り、AF の階層と属性の現在値の読み取り）に限る

## AF SDK の読み込み

利用者向けの仕様（`load_afsdk()`、`AFSDK_ASSEMBLY_DIR`、C# ブリッジ DLL の `AFSDK_BRIDGE_DLL` / `load_bridge` / `is_bridge_loaded`、import の順序）は [docs/api.md](../../../docs/api.md) の「AF SDK の読み込み」。

- 開発・テスト: `load_afsdk()` は呼ばず、疑似 AF SDK を import パスに追加する（pytest は `pyproject.toml` の設定で追加済み）
- C# ブリッジ DLL の読み込みと抽出・バッチ・並列関数の保持は `bridge.py`。疑似 AF SDK には C# ブリッジを要求しない（テストでは `set_column_extractor`・`set_batch_stream_opener`・`set_summaries_stream_opener`・`set_summary_stream_opener`・`set_parallel_fetcher` で差し替える）。古い DLL に新しい並列メソッドがない場合に備え、並列経路はメソッドごとに `supports_parallel(名前)` で確かめてから使う

## 公開 API の実装

公開 API の仕様（メソッド・引数・戻り値・例外）は [docs/api.md](../../../docs/api.md)。実装では次の処理を core（Rust）に任せる。

- 一括取得の結果を要求した順に並べる: `order_results`、`ResolvedPoints` の欠損タグ検出: `order_result_indices`
- `page_size`・`count`・`intervals`・`chunk_max_count`・`max_concurrency` の検査: `check_positive`（`max_concurrency` はさらに上限 `64` を検査）
- 時間窓分割・カーソル境界重複除去・チャンクスライス／結合: `plan_time_windows`・`advance_chunk_cursor`・`slice_point_columns`・`concat_point_columns`・`concat_point_summary_columns`
- サマリーの時間窓分割の条件（`duration` の向き・窓が `duration` の整数倍・イベント重み付けの最後の窓の最小幅）の検査: `check_summary_window`（返した最小幅を `plan_time_windows` の `min_last_window` に渡す）
- 指定時刻の単調性の検査（`chunk_size` での分割の前に `AFTime.UtcSeconds` の列で 1 回）: `check_monotonic_times`
- 複数タグ CSR 結合バッファの検証・デコード: `point_columns_batch_from_buffers`・`point_summary_columns_batch_from_buffers`
- `AFClient` のパスの検査と分割: `parse_element_path` / `parse_attribute_path` / `parse_asset_path`
- 列指向・`iter_*` のメソッドは、取得方法を 1 タグ用（`PIPoint` を受け取る）と一括用（`ResolvedPoints` を受け取る）の 2 つの関数の組（`_Retrieval`）として作り、`_iterate`（遅延）・`_collect_columns` / `_collect_summaries`（全件）に渡す。一括のページングと並列の設定は `_bulk_paging` でまとめて検査する。要求は `iter_*` の最初の `next()` まで送らない
- `summary` の一括取得は `PIPointList.Summary` を 1 回呼ぶ（タグごとに `PIPoint.Summary` を呼ばない）
- `PIPagingConfiguration` は呼び出しごとに新しく生成し、`PageType`・`page_size`・`operation_timeout`（`OperationTimeoutOverride`）を設定する
- .NET の例外は本物・疑似とも `System` 名前空間から import して捕捉する。AF SDK・.NET の例外は境界（`net_errors.translate_errors`）で `AfsdkWrapperError` の派生（`errors.py`）に変換する。一括取得で `OperationCanceledException` を捕捉したときは `paging_config.Error` を取り出し、また直接送出された `AggregateException` も `InnerExceptions` を平坦化して `PointDataError` / `InvalidArgumentError` に変換する

## 変換関数

| 変換 | 内容 |
| --- | --- |
| `AFValue` → `PIValue` | adapters は `Timestamp.UtcSeconds`（本物・疑似とも `float`）、`Value`（`AFEnumerationValue` は `DigitalState` に変換）、`Status` のビット値を取り出し、core の `pi_value_from_parts` / `pi_values_from_parts` / `point_values_from_parts`（Rust）で `PIValue`・`PointValues` を作る（時刻はマイクロ秒に丸める）。`DateTime` を介さないのは、pythonnet 3 では .NET の `DateTime` が Python の `datetime` に自動変換されないため。値の数だけ .NET を呼び出すため、`Timestamp` などのプロパティの参照は 1 値につき 1 回にし、連続して同じ `Status` オブジェクト（`is` で同一）が返る場合は `Convert.ToInt32` の再呼び出しを省く |
| `AFValues` → `PointColumns` | `convert.to_point_columns` は、オプションの C# ブリッジ DLL が読み込まれていれば `ColumnExtractor.ExtractColumns` を 1 回呼び、返却された 4 本の配列を直接 `core.point_columns_from_buffers`（`PyObject_GetBuffer(PyBUF_SIMPLE)`）へ渡して組み立てる。Buffer Protocol 非対応で `TypeError` が起きた場合は、結果オブジェクトに `CopyTo` があれば `ctypes` 経由で Python `bytearray` へ `Marshal.Copy` 一括転送し、なければ `bytes()` へ変換して再試行する。未導入時は Python ループから `core.point_columns_from_parts`（Rust）で組み立てる |
| 複数タグストリーム → `PointColumns` / `PointError`（CSR 一括・有界並列） | 一括列指向取得では、`ColumnExtractor.OpenBatchStream` が有効なら `BatchColumnReader` 経由で CSR 結合バッチを受け取り `core.point_columns_batch_from_buffers`（Rust）で一括デコードする（Buffer Protocol → `CopyTo` → `bytes()` の 3 段経路）。さらに `max_concurrency > 1` かつ `ParallelBatchFetcher` が有効なら `List[AFTimeRange]` を渡して .NET 側有界並列＋有界キューパイプラインで時間窓順に取得する（未導入時は直列経路へ透過フォールバック） |
| エラーを包んだ `AFValue` / `AFValues` → `PointError` | 一括取得で `Status=Bad` かつ `Value` が例外の `AFValue`（またはその 1 件だけの `AFValues`）を `PointError(kind=DATA_ERROR)` にする。一括のサマリーの結果は、どれか 1 つの種別がエラーを包んでいればそのタグを 1 つの `PointError` にする（`convert.summaries_error` / `summary_error`。C# ブリッジの CSR 一括パックと同じ規則） |
| `PIPoint` → `PointInfo` | `Name`, `PointType`, `Step`。`PointType` は `System.Convert.ToInt32` で取り出した値を core の `point_type_from_af_value`（Rust）で変換する |
| core の列挙型 ↔ AF SDK の列挙型 | 値の対応は core（Rust）の `*_af_value` / `*_from_af_value` で求め、AF SDK の列挙型は値から列挙型のコンストラクター（`AFBoundaryType(値)`・`PIPageType(値)` など）で作る。`SummaryType` の集合は `summary_types_af_value` で `AFSummaryTypes` のフラグの値に合成する。サマリーの結果のキー（`AFSummaryTypes`）は `summary_type_from_af_value` で `SummaryType` にする |
| `datetime` → `AFTime` | core の `utc_seconds`（Rust）で求めた UTC の 1970-01-01 からの秒数（`float`）を `AFTime(Double)` に渡す（`AFTime(DateTime)` は pythonnet の型変換に依存するため使わない） |
| `timedelta` → `AFTimeSpan` | `AFTimeSpan(0, 0, 0, 0, 0, 秒数, 0)`。秒数は core の `interval_seconds`（Rust）で求める（`AFTimeSpan(TimeSpan)` は `System.TimeSpan` が必要なため使わない） |
| `timedelta` → `System.TimeSpan` | `System.TimeSpan.FromSeconds(interval_seconds(duration))`（`PIPagingConfiguration.OperationTimeoutOverride` などに渡す） |
| サマリーの結果（`IDictionary<AFSummaryTypes, AFValues>` / `<AFSummaryTypes, AFValue>`）→ `PointSummaries` | `KeyValuePair` を反復してキーの値（`System.Convert.ToInt32`）と `PIValue` のタプルを取り出し、core の `point_summaries_from_parts`（Rust）で組み立てる |
| サマリーの結果 → `PointSummaryColumns` | `convert.to_point_summary_columns` / `summary_to_point_summary_columns`。C# ブリッジが読み込まれていれば種別ごとに `to_point_columns`（`ExtractColumns`）で列にし、core の `point_summary_columns_from_parts` で組み立てる。未導入時は全種別の値を 1 本の列（種別ごとの件数つき）に取り出し、core の `point_summary_columns_from_value_parts`（Rust）を 1 回だけ呼ぶ。一括取得では C# ブリッジの `OpenSummariesBatchStream` / `OpenSummaryBatchStream`（CSR の各エントリが 1 タグの 1 種別。種別は `EntryKeys`）を `point_summary_columns_batch_from_buffers`（Rust）でデコードする |
| `AFValue.Value` のうち上記以外の型 | `Timestamp` 型の PI Point の値など、core の `PIValueData` にない型は `str()` で文字列にする |

## pythonnet の挙動の前提

本物の AF SDK で確認する手段はないため、pythonnet の挙動は文書（pythonnet リポジトリの `CHANGELOG.md` と `doc/source/python.rst`）で確認できたものだけに依存する。疑似 AF SDK は、以下の確認できない挙動を adapters が使った場合にエラーにする。

| 使う挙動 | 根拠 |
| --- | --- |
| ジェネリック型を `List[String]()` のように型を指定して作る | python.rst（Generic types support the subscript syntax） |
| `IEnumerable` / `IEnumerable<T>` を Python の `for` で反復する（`AggregateException.InnerExceptions` を含む） | python.rst（Managed arrays and managed objects that implement the IEnumerable ... can be iterated over） |
| 列挙型を値から `AFSummaryTypes(ビット値)`・`AFBoundaryType(値)`・`PIPageType(値)` のようにコンストラクターで作る | CHANGELOG 3.0.0（use enum members or enum constructor） |
| 静的メソッド（`System.Convert.ToInt32`・`System.TimeSpan.FromSeconds`）を呼ぶ | python.rst（Static methods may be called ... through the class） |
| インデクサー（`PIServers()[name]`、`AFElements[path]` など）を `[]` で呼ぶ | python.rst（Using Indexers: one can call the indexer using standard Python indexing syntax） |
| .NET の例外（`PIException`・`OperationCanceledException`・`AggregateException` 等）を `except` で捕捉する | python.rst（Managed exceptions can be raised and caught in the same way as ordinary Python exceptions） |

| 使わない挙動（文書で確認できない） | 代わりの方法 |
| --- | --- |
| Python の `list` を `IList<T>` / `IEnumerable<T>` の引数に渡す | `convert.to_string_list` / `convert.to_af_time_list`（`AFTime` のままなら `convert.af_time_list`） / `convert.to_af_time_range_list` で `List[String]` / `List[AFTime]` / `List[AFTimeRange]` を作る。`PIPointList` は空で作って `Add` で 1 件ずつ追加する |
| Python の `timedelta` を `System.TimeSpan` の引数・プロパティへ直接渡す | `convert.to_net_time_span`（`System.TimeSpan.FromSeconds`）で `System.TimeSpan` を明示的に作り、`PIPagingConfiguration` の 2 引数コンストラクター後にプロパティへ設定する |
| `int()` で列挙型の値を取り出す（3.0.0 で暗黙の変換は廃止） | `convert.enum_value`（`System.Convert.ToInt32(Object)`） |
| 列挙型のフラグを `\|` で合成する | `int` のビット和を求め、`AFSummaryTypes(ビット値)` で作る |
| `IDictionary` を Python の `dict` として扱う（3.0.0 で .NET のコレクションは Python のコレクションに自動変換されなくなった） | 反復して `KeyValuePair` の `Key` / `Value` を読む |
| `len()` で .NET のコレクションの件数を取る | `Count` プロパティを使う |
| `System.DateTime` と Python の `datetime` の相互変換 | `AFTime.UtcSeconds` と `AFTime(Double)` を使う（上記「変換関数」） |
| `PIPoint` / `PIServer` の Python 側 `__hash__` / `__eq__` への依存 | `point.Name` / `server.Name` の ASCII 小文字比較で重複除去・サーバー一致確認を行う |

- 一括取得でエラーを包んだ値の判定および `AggregateException` の判定は、`isinstance(..., System.Exception)` / `isinstance(..., System.AggregateException)` で調べる。.NET のオブジェクトに対する `isinstance` は文書に明記されていないが、例外を `except`（Python の例外の型の判定）で捕捉できることからの推論として採用する

## 大規模データ取得への対応状況

莫大なデータ点数を OOM・`ArcMaxCollect` 上限・タイムアウトを避けて取得するための要件と全体設計は [docs/large-data-retrieval-design.md](../../../docs/large-data-retrieval-design.md) を参照。Step 1〜4 の項目（`bridge.py` の `PyObject_GetBuffer` / `CopyTo` 安全化、`PIPagingConfiguration` 柔軟化と呼び出しごとの生成・`OperationCanceledException` / `AggregateException` の `Error` 抽出、`ResolvedPoints` 事前解決ハンドル、遅延ストリーミング API、時間窓 / `chunk_max_count` 自動チャンク分割、`PlotValues` 対応、および C# ブリッジの CSR 複数タグ一括抽出・`max_concurrency` 有界並列取得パイプライン連携）と Step 5（サマリー・件数指定・指定時刻の値の列指向・遅延ストリーミング・分割・並列、`summary` の `PIPointList.Summary` による一括化）はすべて実装済み。
