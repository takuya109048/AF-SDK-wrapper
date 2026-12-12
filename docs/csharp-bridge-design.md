# 極小 C# ブリッジ DLL 設計書（O(1) 一括転送）

本物の AF SDK（Windows + `.NET Framework 4.7.2/4.8` + `pythonnet 3`）で大量の時系列値を取得する際に、1 値ごとの Python ⇄ .NET 境界往復（O(N)）を **1 回の呼び出し（O(1)）** に減らすための、オプション C# ブリッジ DLL の設計仕様。

> 本設計の導入判断は、まず [scripts/benchmark_afsdk.py](../scripts/benchmark_afsdk.py) を本物の AF SDK 環境で実行し、`.NET / pythonnet extraction` の比率が全体に対して大きいことを確認してから行う。

## 1. 背景と狙い

現在の `adapters/convert.py`（`to_point_values` / `to_point_columns`）は、10 万件の `AFValues` に対し Python ループから以下の .NET 呼び出しを繰り返す。

1. `IEnumerator` 反復（10 万回）
2. `value.Timestamp` → `timestamp.UtcSeconds`（10 万回）
3. `value.Value`（10 万回）
4. `value.Status`（＋`Convert.ToInt32`、最大 10 万回）

`v0.3.2`＋列指向 API（`PointColumns`）により Rust 側の組み立ては 10 万件あたり約 3 ms まで短縮されたが、本物環境では上記 O(N) の pythonnet 境界往復が律速になり得る。

完全な脱 pythonnet（Rust からの直接 CLR ホスティング）は .NET Framework のバージョン解決・GAC・アパートメント管理など実機固有の保守コストが大きいため、**pythonnet はそのまま活かし、10 万件ループと並列一括取得だけを極小の C# アセンブリ（2 ファイル・外部依存なし）に逃がすハイブリッド方式**を採用する。

```text
AF SDK (.NET) ── C# 1パス JIT ループ（AfsdkWrapper.Bridge.dll）
                        │ 4 本の byte[]（O(1) 呼び出し）
                        ▼
                 adapters（pythonnet：1 回呼ぶだけ、未導入時は既存ループへフォールバック）
                        │ bytes / memoryview
                        ▼
                 core.point_columns_from_buffers（Rust：検証＋PointColumns 構築）
                        │ 読み取り専用 1D memoryview（ゼロコピー）
                        ▼
                 利用者 / NumPy / Arrow / Polars
```

## 2. バイナリ契約（メモリレイアウト）

C# ブリッジが返す 4 本の連続バイト配列は、Rust の `crates/afsdk-core/src/columns.rs` および `afsdk_wrapper.core.point_columns_from_buffers` の仕様（列の意味は [データ型](data-types.md) の `PointColumns`）と完全に一致させる（すべてリトルエンディアン）。

| 列 | C# 出力プロパティ | バイト長 | 要素型 | エンコード規則 |
| --- | --- | --- | --- | --- |
| 1 | `TimestampsUsBytes` | `8 * N` | `int64` (`"q"`) | `AFTime.UtcSeconds` を `Math.Round(s * 1_000_000.0, MidpointRounding.ToEven)` で UNIX エポックからのマイクロ秒 `long` に丸める（`UtcTimestamp::from_seconds` と同一の偶数丸め） |
| 2 | `ValuesBytes` | `8 * N` | `float64` (`"d"`) | 数値型（`double`/`float`/`int`/`uint`/`short`/`ushort`/`long`/`ulong`/`sbyte`/`byte`/`decimal`/`bool`）は IEEE 754 `double`、非数値（`AFEnumerationValue`/`string`/`null` 等）は `double.NaN` |
| 3 | `QualitiesBytes` | `1 * N` | `uint8` (`"B"`) | `(int)status & 192` が `0` → `0` (`BAD`)、`64` → `1` (`QUESTIONABLE`)、それ以外 → `2` (`GOOD`)（`quality_from_status` と同一） |
| 4 | `FlagsBytes` | `1 * N` | `uint8` (`"B"`) | `bit0 (1)` = `((int)status & 60) != 0`（`substituted`）、`bit1 (2)` = `((int)status & 32768) != 0`（`annotated`）、`bit2 (4)` = 数値格納あり（`numeric`） |

### なぜ `byte[]` と `CopyTo` を併用するのか

- `.NET` 側では 1024 件（8 KB、LOH 閾値 85 KB 未満の Gen0 SOH）の小さな作業配列を介してリトルエンディアン `byte[]` へ直接書き込むことで、従来の `long[]` / `double[]` + `byte[]` の **LOH 二重確保を廃止**している（空の `AFValues` では空配列を再利用し新規確保しない）。
- Python 側はまず 4 本の `byte[]` をそのまま `afsdk_wrapper.core.point_columns_from_buffers`（`PyObject_GetBuffer(PyBUF_SIMPLE)`）へ渡す。`pythonnet 3` が `.NET` 配列の Buffer Protocol に対応していない環境でも `bytes(net_byte_array)` の O(N) 反復へ落ちないよう、各結果クラスは `System.Runtime.InteropServices.Marshal.Copy` を使う `CopyTo(...)`（`unsafe` 不要・ネイティブ `memcpy`）を備える。
- Rust 側で範囲・長さ・品質コード・未定義フラグビットを検証し、既存の `PointColumns` として返す。

## 3. 複数タグ CSR 一括パックと有界並列パイプライン

多タグ一括取得や長期間の時間窓分割で、タグ数 T に比例する Python ⇄ .NET ⇄ Rust の境界往復 O(T) と直列 I/O の律速を解消するため、以下の 2 つの拡張を提供する。

### 3.1 複数タグ CSR 結合契約（`BatchColumnPackResult` / `BatchColumnReader`）

1 バッチ分の複数タグ（最大 `maxTags` タグまたは総イベント数 `maxEvents` 到達単位）を 1 本の CSR（Compressed Sparse Row）結合配列へパックし、1 回の境界呼び出しで `afsdk_wrapper.core.point_columns_batch_from_buffers` へ渡す。

| プロパティ | 型 | 内容 |
| --- | --- | --- |
| `WindowIndex` | `int` | 時間窓インデックス（単一ストリーム時は `0`、並列時間窓取得時は `0..W-1`。`InterpolatedValuesAtTimes` の時刻の列の分割では部分の番号） |
| `TagCount` | `int` | エントリー数 T（`PointNames.Length`。サマリーのバッチでは 1 タグにつき種別の数だけ） |
| `TotalEventCount` | `int` | バッチ内の総イベント数 N |
| `PointNames` | `string[]` | 長さ T のタグ名配列 |
| `OffsetsBytes` | `byte[]` | 長さ `8 * (T + 1)` のリトルエンディアン `int64` 累積オフセット（先頭 `0`・単調非減少・末尾 `N`） |
| `TimestampsUsBytes` / `ValuesBytes` / `QualitiesBytes` / `FlagsBytes` | `byte[]` | §2 と同一レイアウトで N 件分を連結したバイト配列 |
| `ErrorPointNames` / `ErrorMessages` | `string[]` | バルクストリーム中でエラーを包んでいたタグ名とメッセージ（`AFValues` が例外 1 件かつ `!IsGood`。サマリーではいずれかの種別がエラーならタグ 1 件のエラー） |
| `EntryKeys` | `int[]` | サマリーのバッチ（`Summaries` / `Summary`）でエントリーごとのサマリー種別（`AFSummaryTypes` の 1 つのフラグの値）。それ以外のバッチでは空。旧版の DLL にはない |

- `ColumnExtractor.OpenBatchStream(IEnumerable<AFValues> stream, int maxTags, int maxEvents) -> BatchColumnReader`（`IDisposable`）: `IEnumerator<AFValues>` を遅延反復しながら作業配列を再利用し、`ReadNextBatch()` で `BatchColumnPackResult`（終端時は `null`）を返す。
- `ColumnExtractor.OpenSummariesBatchStream(IEnumerable<IDictionary<AFSummaryTypes, AFValues>>, int maxTags, int maxEvents)` / `OpenSummaryBatchStream(IEnumerable<IDictionary<AFSummaryTypes, AFValue>>, int maxTags, int maxEvents)`: `PIPointList.Summaries` / `PIPointList.Summary` の結果を、1 タグにつき種別の数だけのエントリー（`EntryKeys` 付き。`Summary` は各エントリー 1 件）としてパックする。Python は `afsdk_wrapper.core.point_summary_columns_batch_from_buffers`（Rust）で `PointSummaryColumns` へ一括デコードする。
- `maxTags` は 1 タグの結果（サマリーでは種別の数だけのエントリー、エラーは 1 件）を 1 件として数え、1 タグの結果を複数のバッチに分けない（上限を超える 1 タグの結果は単独のバッチにし、フラッシュ後の作業バッファは保持上限を超えている場合は解放して LOH 肥大化の居残りを防ぐ）。
- `BatchColumnPackResult.CopyTo(long offsetsPtr, long tsPtr, long valPtr, long qPtr, long fPtr)`: 必要なポインタをすべて非ゼロ検証してから 5 本のバッファを `Marshal.Copy` で一括転送する。

### 3.2 有界並列取得＋有界キューパイプライン（`ParallelBatchFetcher` / `ParallelBatchReader`）

Python GIL や pythonnet のスレッド制約を避けるため、並列バルク I/O と CSR パックを .NET 側（`Task` + `BlockingCollection<BatchColumnPackResult>`）に閉じ込める。

- **公開 API**: `ParallelBatchFetcher.OpenRecordedParallel` / `OpenInterpolatedParallel` / `OpenPlotParallel` / `OpenSummariesParallel`（時間窓ごと）、`OpenSummaryParallel` / `OpenRecordedByCountParallel` / `OpenInterpolatedByCountParallel`（時間窓 1 つ、タグのバケットごと）、`OpenInterpolatedAtTimesParallel`（時刻の列を `timesPerChunk` 件ずつの部分に分け、部分を時間窓として扱う）。いずれも `ParallelBatchReader : IDisposable` を返す。
- **追加したメソッドがない旧版の DLL**: Python は各メソッドの有無を呼び出しごとに確かめ、ないメソッドだけ直列の経路へ透過的にフォールバックする（`EntryKeys` がない旧版の `BatchColumnPackResult` も同様に、サマリーでは CSR 一括パックを使わない）。
- **タグバケット × 時間窓分割と並列度上限**: `maxConcurrency`（`1..=64` に制限、無制限並列を禁止）に応じてタグ配列をバケット分割し、時間窓 `IList<AFTimeRange>` と組み合わせて割り当てる。`PIPointList` のスレッドセーフティを保つため、同一の `PIPointList` インスタンスを複数ワーカーで共有せず、各作業実行ごとに独立した `PIPointList` と `PIPagingConfiguration`（`PageType`・`PageSize`・任意 `OperationTimeoutOverride`〔1 tick 以上・`TimeSpan.MaxValue` 以下に検証〕）を生成して呼び出す。
- **時間窓順の厳密保持と有界バックプレッシャー**: 同時に走らせる時間窓数を `activeWindows` に制限し、窓ごとの有界 `BlockingCollection`（容量は `queueCapacity` に基づく）へ書き込む。消費者（`ReadNextBatch()`）は常に最古の時間窓から順に読み切り、窓ごとの `CompleteAdding()` と `Dispose()` はロックで排他する。これにより、**デッドロック・解放競合なし・ピークメモリ O(`queueCapacity` × `batchMaxEvents`) 一定・チェックポイント互換の厳密な時間窓順**を両立する。
- **例外伝播と安全な中断**: バルク呼び出しで `OperationCanceledException` が発生した場合は `pagingConfig.Error`（`AggregateException` は平坦化し、単一内部例外は展開）を取り出して全ワーカーをキャンセルし、`ReadNextBatch()` から元の例外型を保持して再送出する。ワーカーは各ページの `MoveNext()` 前後でキャンセルを確認し、利用者が途中で `Dispose()` した場合も全ワーカーをキャンセル・待機して解放する。

## 4. リファレンス実装（C#）

ターゲットフレームワークは PI AF SDK が動作する `.NET Framework 4.7.2`（`net472`）とし、参照アセンブリは `OSIsoft.AFSDK.dll` のみ。現場の Windows マシンに .NET SDK が入っていない場合でも Windows 標準の `csc.exe`（`.NET Framework 4.x`）でビルドできるよう、実装本体はすべて C# 5 互換構文・`unsafe` 不使用で [bridge/AfsdkWrapper.Bridge/](../bridge/AfsdkWrapper.Bridge/README.md) に配置している（`ColumnExtractor.cs`・`ParallelBatchFetcher.cs`・`AfsdkWrapper.Bridge.csproj`・`build.ps1`・`tests/`）。

- 単一タグ抽出: `ColumnExtractor.ExtractColumns(AFValues) -> ColumnPackResult`
- CSR バッチ抽出: `ColumnExtractor.OpenBatchStream(IEnumerable<AFValues>, int maxTags, int maxEvents) -> BatchColumnReader`、サマリーは `OpenSummariesBatchStream` / `OpenSummaryBatchStream`
- 有界並列パイプライン: `ParallelBatchFetcher.OpenRecordedParallel` / `OpenInterpolatedParallel` / `OpenPlotParallel` / `OpenSummariesParallel` / `OpenSummaryParallel` / `OpenRecordedByCountParallel` / `OpenInterpolatedByCountParallel` / `OpenInterpolatedAtTimesParallel` -> `ParallelBatchReader`
- ビルド手順とスタブを使ったローカル単体テストの実行手順は [bridge/AfsdkWrapper.Bridge/README.md](../bridge/AfsdkWrapper.Bridge/README.md) を参照。

## 5. 読み込み・フォールバック方針

- ブリッジ DLL は**任意の高速化コンポーネント**とし、未配置でも既存機能が 100% 動作する設計にする。
- `load_afsdk()` 時に環境変数 `AFSDK_BRIDGE_DLL` があれば `clr.AddReference` で読み込み（`load_bridge(dll_path)` で明示的に読み込むこともできる）、失敗・未指定時は既存の Python ループ（`convert.to_point_columns`）にフォールバックする。wheel には DLL を同梱しない（下記「配布」）。
- 疑似 AF SDK には C# ブリッジを要求せず、既存の `to_point_columns`・`point_columns_from_buffers`・`point_columns_batch_from_buffers` の単体テストと C# スタブテストで契約を継続検証する。

## 6. 実機導入前の確認事項（未検証）

本物の AF SDK が動く Windows 環境が手元になく、以下は実機での検証が必要。

1. `scripts/benchmark_afsdk.py --mode real` で `.NET / pythonnet extraction` が実運用上のボトルネックであることを確認する
2. `pythonnet 3` で `byte[]` から Python `bytes` / `memoryview` への変換コスト（`PyObject_GetBuffer` 対 `CopyTo`（`Marshal.Copy`）対 `bytes(net_byte_array)`、および `isinstance(..., collections.abc.Buffer)` の真偽）を実測し、最適な転送経路を確認する
3. 実機で `Float16` / `Float32` / `Float64` / `Int16` / `Int32` / `Digital` / `String` / `Timestamp` の各タグに対し、既存 `to_point_columns` と C# ブリッジ＋Rust デコードの出力 `PointColumns` が完全一致（`==`）することを検証する
4. `ParallelBatchFetcher` の実機並列度上限と PI Data Archive の同時バルククエリ上限（`PIPagingConfiguration.MaximumRetries` 発動有無）・`PIPointList` のスレッド安全性を確認する
5. 署名と、`OSIsoft.AFSDK.dll` のバージョン差異・リダイレクトへの影響を確認する（配布形態は下記「配布」のとおり、ソースを配って実機でビルドする）

## 7. 配布

- ビルド済みの DLL は配布しない。DLL は `OSIsoft.AFSDK.dll` を参照してコンパイルする必要があり、AF SDK のない CI ではビルドできないため
- GitHub Release の zip に `bridge/AfsdkWrapper.Bridge/`（ソース・`build.ps1`・スタブテスト）と本設計書・計測スクリプト（`scripts/benchmark_afsdk.py`）を同梱し、利用者が AF SDK の入った Windows で `build.ps1` を実行して DLL を作る（手順は [使い方ガイド](usage.md) の「C# ブリッジ DLL で高速化する」）。zip に入れるファイルの一覧は `.github/release-files.txt`
