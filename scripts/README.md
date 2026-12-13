# scripts（開発・実機計測ツール）

開発・性能検証に使うスタンドアロン実行スクリプト。`afsdk-wrapper` 本体の wheel には同梱しない。`benchmark_afsdk.py` と本 README は、本物の AF SDK の環境で使えるよう GitHub Release の zip に同梱する（zip を展開したフォルダーで実行する。`--mode fake` はリポジトリの疑似 AF SDK が必要なため、リポジトリでのみ使える）。

## `benchmark_afsdk.py`（実機ボトルネック計測）

本物の AF SDK（Windows + `pythonnet`）または疑似 AF SDK 上で、`recorded_values` の処理時間をフェーズ別に分解して計測するスクリプト。

### 計測する内訳

1 回の取得結果（同じ `AFValues`）に対し、以下を `timeit.repeat` で繰り返し計測し、最小値と中央値を出力する。

| 項目 | 計測対象 | 分かること |
| --- | --- | --- |
| `afsdk_recorded_values_ms` | `PIPoint.RecordedValues(...)` | PI サーバー通信＋アーカイブ読み出しの純粋な I/O 時間 |
| `net_iterate_only_ms` | `for _ in af_values:` | pythonnet の `IEnumerator` 反復コスト |
| `net_timestamp_utc_seconds_ms` | `v.Timestamp.UtcSeconds` | `AFTime` 参照＋`UtcSeconds` 取り出しコスト |
| `net_value_ms` | `v.Value` | `.NET` 値プロパティ取り出しコスト |
| `net_status_to_int32_ms` | `Convert.ToInt32(v.Status)` | キャッシュなしの `Status` 整数化コスト |
| `net_status_cached_ms` | `is` キャッシュ付き `Status` 整数化 | 本物 pythonnet で `is` 同一キャッシュが効くかとヒット率（`status_cache_hit_rate`） |
| `rust_point_values_from_parts_ms` | `point_values_from_parts(...)` | Rust 側での `PointValues` / `PIValue` 組み立て時間 |
| `wrapper_to_point_values_ms` | `convert.to_point_values(...)` | `.NET` 取り出し＋Rust 組み立ての合計変換時間 |
| `wrapper_to_point_columns_python_ms` | Python ループ＋`point_columns_from_parts(...)` | ブリッジなしでの列指向変換時間 |
| `wrapper_to_point_columns_ms` | `convert.to_point_columns(...)` | 現在の設定（ブリッジ有効時はブリッジ経路）での列指向変換時間 |
| `bridge_extract_columns_ms` | `ColumnExtractor.ExtractColumns(...)` | C# ブリッジ有効時のみ出力。C# 側の 1 パス抽出時間 |
| `client_recorded_values_ms` | `PIClient.recorded_values(...)` | タグ解決・I/O・変換を含むエンドツーエンド時間 |
| `client_recorded_values_columns_ms` | `PIClient.recorded_values_columns(...)` | 列指向 API でのエンドツーエンド時間 |
| `timestamp_materialize_ms` | 全件の `.timestamp` 初回参照 | 遅延 `datetime` 生成の合計時間 |

- C# ブリッジが有効な場合は、既存 Python 経路（`convert._to_point_columns_python`）とブリッジ経路（`convert.to_point_columns`）の `PointColumns` 出力が一致するかも検証し、`bridge_output_equal` として出力する（数値列の同一位置にある IEEE 754 `NaN` は一致として扱う）

#### 複数タグ一括取得（`--tags` / `--fake-tags`）の内訳

`--tags`（複数タグをカンマ区切り、または複数回指定）または `--fake-tags 2` 以上を指定すると、単一タグ計測に加えて `PIPointList.RecordedValues` による複数タグ一括取得も計測する（`bulk` セクション）。`--page-type`（`tag` = `PIPageType.TagCount` / `event` = `PIPageType.EventCount`）・`--page-size`・`--max-concurrency`（C# ブリッジの有界並列度、既定 `1`）を切り替えて比較できる。

| 項目 | 計測対象 | 分かること |
| --- | --- | --- |
| `bulk_afsdk_recorded_values_ms` | `PIPointList.RecordedValues(..., paging_config, max_count)` の反復完了 | 指定ページング設定での複数タグ一括 I/O 時間 |
| `bulk_to_point_columns_python_ms` | 全タグの Python ループ列指向変換 | ブリッジなしでの全タグ変換時間 |
| `bulk_to_point_columns_ms` | 全タグの `convert.to_point_columns(...)` | 現在の設定（ブリッジ有効時はブリッジ経路）での全タグ変換時間 |
| `bulk_bridge_extract_columns_ms` | 全タグの `ColumnExtractor.ExtractColumns(...)` | C# ブリッジ有効時のみ出力。全タグ分の C# 抽出合計時間 |
| `bulk_bridge_csr_batch_ms` | `List[AFValues]` → `BatchColumnReader` + Rust `point_columns_batch_from_buffers` | C# バッチブリッジ有効時のみ出力。CSR 一括パック＋デコード合計時間 |
| `client_bulk_recorded_values_columns_ms` | `PIClient.recorded_values_columns(tags, ..., max_concurrency=...)` | タグ解決・I/O・変換・並べ替えを含むエンドツーエンド時間 |

#### Buffer Protocol / `.NET` 配列転送診断（`--mode real` または `--probe-buffers`）

`--mode real`（または `--probe-buffers` 明示指定）では、.NET 配列（`Byte[]`・`Int64[]`・`Double[]`、ブリッジ有効時は `ColumnPackResult.TimestampsUsBytes` も対象。`--mode fake` では Python の `bytes` / `array.array("q")` / `array.array("d")` で動作検証）に対し、以下を `buffer_probe` セクションに出力する。

- 各配列の `isinstance(arr, collections.abc.Buffer)` の真偽と、`memoryview(arr)`（C レベル `PyObject_GetBuffer`）の成否・フォーマット・バイト長
- `memoryview(arr)` 取得時間と `bytes(arr)` 変換時間の比較（`Int64[]` には 255 超の値を入れて `bytes()` の誤成功を避ける）
- `point_columns_from_buffers` へ直接渡した場合・`CopyTo`（`Marshal.Copy`、対応ブリッジ時。件数が `sample_count` と異なる場合は `copy_to_sample_count` として明示）・`bytes(...)` 変換経由の比較
- `Int64[]` / `Double[]` / `Byte[]` / `Byte[]` を `Buffer.BlockCopy` なしで直接 `point_columns_from_buffers` へ渡せるか（`typed_arrays_direct_from_buffers_ok` と処理時間）

### 実行方法

#### 本物の AF SDK 環境（Windows）

`afsdk-wrapper` をインストール済みの仮想環境（`[afsdk]` extras 込み）で実行する。

```bash
# 単一タグのボトルネック内訳＋Buffer Protocol 診断
python scripts/benchmark_afsdk.py --mode real --server PIDA01 --tag Plant.Flow --start "*-7d" --end "*" --repeat 5 --json-out bench_real.json

# 複数タグ一括取得と PIPageType.EventCount・有界並列（--max-concurrency）の計測
python scripts/benchmark_afsdk.py --mode real --server PIDA01 --tags "Plant.Flow,Plant.Temp,Plant.Press" --page-type event --page-size 100000 --max-concurrency 4 --start "*-7d" --end "*" --repeat 5 --json-out bench_bulk_event.json
```

- `--server` を省略すると既定の PI Data Archive へ接続する
- `OSIsoft.AFSDK.dll` が GAC にない場合は、事前に環境変数 `AFSDK_ASSEMBLY_DIR` を設定する
- C# ブリッジ DLL を併用して比較する場合は、環境変数 `AFSDK_BRIDGE_DLL` に `AfsdkWrapper.Bridge.dll` のパスを設定する（`bridge_loaded: true` となり、Python ループ列指向と C# ブリッジ列指向の比較および出力等価性検証 `bridge_output_equal` を行う）
- `--mode real` では `--tag` と `--tags` の少なくとも一方を指定する（`--tags` のみ指定した場合、単一タグ内訳は先頭タグで計測する）

#### 疑似 AF SDK 環境（開発・CI）

```bash
# 単一タグ（10 万件）
PYTHONPATH=fakes/afsdk python scripts/benchmark_afsdk.py --mode fake --fake-count 100000 --repeat 5

# 複数タグ（10 タグ × 1 万件）＋ EventCount ページング＋ Buffer Protocol 診断
PYTHONPATH=fakes/afsdk python scripts/benchmark_afsdk.py --mode fake --fake-tags 10 --fake-count 10000 --page-type event --page-size 50000 --probe-buffers --repeat 5
```

### 結果の読み方（次段階の高速化の判断基準）

出力末尾に `client_recorded_values_ms` に対する 3 つの内訳比率を表示する。

- **PI I/O 比率が大半**: ボトルネックはサーバー通信・アーカイブ読み出し。取得期間の分割やページング種別（`EventCount` / `TagCount`）・ページサイズ・有界並列化が主対象になる
- **`.NET` / pythonnet 取り出し比率が大きい**: 1 値ごとの Python ⇄ .NET 境界往復（O(N)）が律速。C# ブリッジ DLL 等で境界往復を O(1) にまとめる高速化が有効
- **Rust 組み立て / `timestamp` 生成比率が大きい**: `PIValue` オブジェクトを件数分生成するコストが律速。列指向 API（連続配列 + `memoryview`）が有効
- **`buffer_probe.typed_arrays_direct_from_buffers_ok` が `True`**: `pythonnet 3` が `Int64[]` / `Double[]` を直接 Buffer Protocol で公開しているため、C# ブリッジ側の `Buffer.BlockCopy`（`byte[]` 二重確保）を省く最適化が有力になる
