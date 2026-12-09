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

完全な脱 pythonnet（Rust からの直接 CLR ホスティング）は .NET Framework のバージョン解決・GAC・アパートメント管理など実機固有の保守コストが大きいため、**pythonnet はそのまま活かし、10 万件ループだけを極小の C# クラス（1 ファイル・外部依存なし）に逃がすハイブリッド方式**を採用する。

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

C# ブリッジが返す 4 本の連続バイト配列は、[crates/afsdk-core/src/columns.rs](../crates/afsdk-core/src/columns.rs) および `afsdk_wrapper.core.point_columns_from_buffers` の仕様と完全に一致させる（すべてリトルエンディアン）。

| 列 | C# 出力プロパティ | バイト長 | 要素型 | エンコード規則 |
| --- | --- | --- | --- | --- |
| 1 | `TimestampsUsBytes` | `8 * N` | `int64` (`"q"`) | `AFTime.UtcSeconds` を `Math.Round(s * 1_000_000.0, MidpointRounding.ToEven)` で UNIX エポックからのマイクロ秒 `long` に丸める（`UtcTimestamp::from_seconds` と同一の偶数丸め） |
| 2 | `ValuesBytes` | `8 * N` | `float64` (`"d"`) | 数値型（`double`/`float`/`int`/`uint`/`short`/`ushort`/`long`/`ulong`/`sbyte`/`byte`/`decimal`/`bool`）は IEEE 754 `double`、非数値（`AFEnumerationValue`/`string`/`null` 等）は `double.NaN` |
| 3 | `QualitiesBytes` | `1 * N` | `uint8` (`"B"`) | `(int)status & 192` が `0` → `0` (`BAD`)、`64` → `1` (`QUESTIONABLE`)、それ以外 → `2` (`GOOD`)（`quality_from_status` と同一） |
| 4 | `FlagsBytes` | `1 * N` | `uint8` (`"B"`) | `bit0 (1)` = `((int)status & 60) != 0`（`substituted`）、`bit1 (2)` = `((int)status & 32768) != 0`（`annotated`）、`bit2 (4)` = 数値格納あり（`numeric`） |

### なぜ `byte[]` で渡すのか

- `.NET` の `long[]` / `double[]` を pythonnet 3 で Python に渡すと反復処理で O(N) コストが残りやすいが、`byte[]` は C# 側で `Buffer.BlockCopy`（1 回の `memcpy`）により連続バイト列へ変換でき、Python 側では `bytes(result.TimestampsUsBytes)` 等で O(1) 一括変換できる（ただし `bytes(net_byte_array)` が pythonnet 3 で O(1) になるかは実機検証項目とする）。
- Python 側は受け取った 4 つのバッファをそのまま `afsdk_wrapper.core.point_columns_from_buffers(point_name, ts_buf, val_buf, q_buf, flag_buf)` へ渡す。Rust 側で範囲・長さ・品質コード・未定義フラグビットを検証し、既存の `PointColumns` として返す。

## 3. リファレンス実装（C#）

ターゲットフレームワークは PI AF SDK が動作する `.NET Framework 4.7.2`（`net472`）とし、参照アセンブリは `OSIsoft.AFSDK.dll` のみ。

### `AfsdkWrapper.Bridge.csproj`（案）

```xml
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net472</TargetFramework>
    <AssemblyName>AfsdkWrapper.Bridge</AssemblyName>
    <RootNamespace>AfsdkWrapper.Bridge</RootNamespace>
    <LangVersion>latest</LangVersion>
    <Optimize>true</Optimize>
  </PropertyGroup>
  <ItemGroup>
    <Reference Include="OSIsoft.AFSDK">
      <HintPath>$(AFSDK_ASSEMBLY_DIR)\OSIsoft.AFSDK.dll</HintPath>
      <Private>false</Private>
    </Reference>
  </ItemGroup>
</Project>
```

### `ColumnExtractor.cs`（案）

```csharp
using System;
using OSIsoft.AF.Asset;

namespace AfsdkWrapper.Bridge
{
    public sealed class ColumnPackResult
    {
        public int Count { get; }
        public byte[] TimestampsUsBytes { get; }
        public byte[] ValuesBytes { get; }
        public byte[] QualitiesBytes { get; }
        public byte[] FlagsBytes { get; }

        public ColumnPackResult(
            int count,
            byte[] timestampsUsBytes,
            byte[] valuesBytes,
            byte[] qualitiesBytes,
            byte[] flagsBytes)
        {
            Count = count;
            TimestampsUsBytes = timestampsUsBytes;
            ValuesBytes = valuesBytes;
            QualitiesBytes = qualitiesBytes;
            FlagsBytes = flagsBytes;
        }
    }

    public static class ColumnExtractor
    {
        private const int QualityMask = 192;
        private const int Questionable = 64;
        private const int SubstatusMask = 60;
        private const int AnnotatedMask = 32768;

        private const byte QualityBad = 0;
        private const byte QualityQuestionable = 1;
        private const byte QualityGood = 2;

        private const byte FlagSubstituted = 1;
        private const byte FlagAnnotated = 2;
        private const byte FlagNumeric = 4;

        private const double MicrosLimit = 9223372036854775808.0; // 2^63

        public static ColumnPackResult ExtractColumns(AFValues values)
        {
            if (values == null)
            {
                throw new ArgumentNullException(nameof(values));
            }

            int count = values.Count;
            var timestamps = new long[count];
            var nums = new double[count];
            var qualities = new byte[count];
            var flags = new byte[count];

            for (int i = 0; i < count; i++)
            {
                AFValue item = values[i];
                double utcSeconds = item.Timestamp.UtcSeconds;
                double rounded = Math.Round(utcSeconds * 1_000_000.0, MidpointRounding.ToEven);
                if (double.IsNaN(rounded) || double.IsInfinity(rounded)
                    || rounded < -MicrosLimit || rounded >= MicrosLimit)
                {
                    throw new ArgumentOutOfRangeException(nameof(values), $"UTC seconds out of range: {utcSeconds}");
                }
                timestamps[i] = (long)rounded;

                int status = (int)item.Status;
                if (status < 0)
                {
                    throw new ArgumentOutOfRangeException(nameof(values), $"status must not be negative: {status}");
                }

                int qBits = status & QualityMask;
                qualities[i] = qBits == 0 ? QualityBad : (qBits == Questionable ? QualityQuestionable : QualityGood);

                byte f = 0;
                if ((status & SubstatusMask) != 0) f |= FlagSubstituted;
                if ((status & AnnotatedMask) != 0) f |= FlagAnnotated;

                if (TryToDouble(item.Value, out double numeric))
                {
                    nums[i] = numeric;
                    f |= FlagNumeric;
                }
                else
                {
                    nums[i] = double.NaN;
                }
                flags[i] = f;
            }

            var tsBytes = new byte[count * sizeof(long)];
            var valBytes = new byte[count * sizeof(double)];
            Buffer.BlockCopy(timestamps, 0, tsBytes, 0, tsBytes.Length);
            Buffer.BlockCopy(nums, 0, valBytes, 0, valBytes.Length);
            return new ColumnPackResult(count, tsBytes, valBytes, qualities, flags);
        }

        private static bool TryToDouble(object raw, out double result)
        {
            switch (raw)
            {
                case double d: result = d; return true;
                case float f: result = f; return true;
                case int i: result = i; return true;
                case long l: result = l; return true;
                case short s: result = s; return true;
                case bool b: result = b ? 1.0 : 0.0; return true;
                case uint ui: result = ui; return true;
                case ulong ul: result = ul; return true;
                case ushort us: result = us; return true;
                case byte by: result = by; return true;
                case sbyte sb: result = sb; return true;
                case decimal dec: result = (double)dec; return true;
                default: result = double.NaN; return false;
            }
        }
    }
}
```

## 4. 読み込み・フォールバック方針

- ブリッジ DLL は**任意の高速化コンポーネント**とし、未配置でも既存機能が 100% 動作する設計にする。
- `load_afsdk()` 時に環境変数 `AFSDK_BRIDGE_DLL`（または wheel 同梱パス）があれば `clr.AddReference` で読み込み、失敗・未指定時は既存の Python ループ（`convert.to_point_columns`）にフォールバックする。
- 疑似 AF SDK には C# ブリッジを要求せず、既存の `to_point_columns` と `point_columns_from_buffers` の単体テストで双方の契約を継続検証する。

## 5. 実機導入前の確認事項（未検証）

本物の AF SDK が動く Windows 環境が手元になく、以下は実機での検証が必要。

1. `scripts/benchmark_afsdk.py --mode real` で `.NET / pythonnet extraction` が実運用上のボトルネックであることを確認する
2. `pythonnet 3` で `byte[]` から Python `bytes` / `memoryview` への変換コスト（`bytes(net_byte_array)` 対 `System.Runtime.InteropServices.Marshal.Copy` やポインタ経由）を実測し、O(1) 転送になる変換手段を確定する
3. 実機で `Float16` / `Float32` / `Float64` / `Int16` / `Int32` / `Digital` / `String` / `Timestamp` の各タグに対し、既存 `to_point_columns` と C# ブリッジ＋`point_columns_from_buffers` の出力 `PointColumns` が完全一致（`==`）することを検証する
4. 配布形態（`AfsdkWrapper.Bridge.dll` をどのタイミングでビルド・署名・同梱するか、`OSIsoft.AFSDK.dll` のバージョン差異・リダイレクトへの影響）を決める
