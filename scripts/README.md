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

### 実行方法

#### 本物の AF SDK 環境（Windows）

`afsdk-wrapper` をインストール済みの仮想環境（`[afsdk]` extras 込み）で実行する。

```bash
python scripts/benchmark_afsdk.py --mode real --server PIDA01 --tag Plant.Flow --start "*-7d" --end "*" --repeat 5 --json-out bench_real.json
```

- `--server` を省略すると既定の PI Data Archive へ接続する
- `OSIsoft.AFSDK.dll` が GAC にない場合は、事前に環境変数 `AFSDK_ASSEMBLY_DIR` を設定する
- C# ブリッジ DLL を併用して比較する場合は、環境変数 `AFSDK_BRIDGE_DLL` に `AfsdkWrapper.Bridge.dll` のパスを設定する（`bridge_loaded: true` となり、Python ループ列指向と C# ブリッジ列指向の両方を並べて出力する）

#### 疑似 AF SDK 環境（開発・CI）

```bash
PYTHONPATH=fakes/afsdk python scripts/benchmark_afsdk.py --mode fake --fake-count 100000 --repeat 5
```

### 結果の読み方（次段階の高速化の判断基準）

出力末尾に `client_recorded_values_ms` に対する 3 つの内訳比率を表示する。

- **PI I/O 比率が大半**: ボトルネックはサーバー通信・アーカイブ読み出し。取得期間の分割やページサイズ・並列化が主対象になる
- **`.NET` / pythonnet 取り出し比率が大きい**: 1 値ごとの Python ⇄ .NET 境界往復（O(N)）が律速。C# ブリッジ DLL 等で境界往復を O(1) にまとめる高速化が有効
- **Rust 組み立て / `timestamp` 生成比率が大きい**: `PIValue` オブジェクトを件数分生成するコストが律速。列指向 API（連続配列 + `memoryview`）が有効
