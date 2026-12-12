# AfsdkWrapper.Bridge（オプション C# ブリッジ DLL）

本物の AF SDK（Windows + `.NET Framework 4.7.2/4.8` + `pythonnet 3`）で `AFValues` を 1 パスの JIT 最適化ループで列指向リトルエンディアンバイト列へ変換し、Python ⇄ .NET の境界往復を削減するためのオプション DLL。単一タグ抽出（LOH 二重確保の削減・`CopyTo` 対応）に加え、複数タグ CSR 一括パック（`BatchColumnReader`）および .NET 側有界並列取得＋有界キューパイプライン（`ParallelBatchFetcher`）を提供する。

設計の背景・バイナリ契約・フォールバック方針の詳細は [docs/csharp-bridge-design.md](../../docs/csharp-bridge-design.md) を参照。

ビルド済みの DLL は配布しない。本フォルダーは GitHub Release の zip にも同梱しているため、zip を展開したフォルダーで次の手順を実行してビルドする（コマンドは展開したフォルダー、またはリポジトリのルートで実行する）。ビルドした DLL の使い方は [使い方ガイド](../../docs/usage.md) の「C# ブリッジ DLL で高速化する」を参照。

## 構成

| パス | 内容 |
| --- | --- |
| `ColumnExtractor.cs` | C# 5 互換の列抽出実装（`ColumnPackResult`・`ColumnExtractor.ExtractColumns`・`BatchColumnPackResult`・`BatchColumnReader`・`ColumnExtractor.OpenBatchStream`・サマリーの `OpenSummariesBatchStream` / `OpenSummaryBatchStream`） |
| `ParallelBatchFetcher.cs` | C# 5 互換の有界並列取得＋有界キューパイプライン実装（`ParallelBatchFetcher`・`ParallelBatchReader`。記録値・内挿値・プロット値・サマリー・件数指定・指定時刻の取得） |
| `AfsdkWrapper.Bridge.csproj` | `.NET Framework 4.7.2`（`net472`）向けプロジェクトファイル（`dotnet build` / `msbuild` 用） |
| `build.ps1` | Windows 標準の `.NET Framework 4.x` コンパイラ（`csc.exe`）で .NET SDK なしに DLL をビルドするスクリプト |
| `tests/` | `OSIsoft.AFSDK.dll` がない開発環境で、公式リファレンス準拠の最小スタブに対してコンパイル・動作検証を行う C# 単体テスト |

## 本物 AF SDK 環境（Windows）でのビルド

### 方法 1: Windows 標準の `csc.exe` を使う（.NET SDK 不要・推奨）

```powershell
# OSIsoft.AFSDK.dll が標準パス（PIPC / GAC）にない場合は環境変数を設定
$env:AFSDK_ASSEMBLY_DIR = "C:\Program Files (x86)\PIPC\AF\PublicAssemblies\4.0"

powershell -ExecutionPolicy Bypass -File .\bridge\AfsdkWrapper.Bridge\build.ps1
```

既定では `bridge/AfsdkWrapper.Bridge/bin/Release/AfsdkWrapper.Bridge.dll` に出力される。出力先は `-OutDir` で変更できる。`build.ps1` は `-AfsdkDll`・`AFSDK_ASSEMBLY_DIR`・`PIHOME64`・`PIHOME`・標準の `PIPC` パス・GAC（アセンブリバージョン降順）の順で `OSIsoft.AFSDK.dll` を探す。

### 方法 2: `dotnet build` を使う（.NET SDK 導入済み環境）

```powershell
# 標準パスにない場合のみ指定
$env:AFSDK_ASSEMBLY_DIR = "C:\Program Files (x86)\PIPC\AF\PublicAssemblies\4.0"
dotnet build bridge/AfsdkWrapper.Bridge/AfsdkWrapper.Bridge.csproj -c Release
```

`dotnet build` でも同様に `bridge/AfsdkWrapper.Bridge/bin/Release/AfsdkWrapper.Bridge.dll` に出力される。

## 開発環境でのローカル検証（スタブ参照テスト）

本物の `OSIsoft.AFSDK.dll` がない Windows 環境でも、公式リファレンスと同一シグネチャの最小スタブ（`tests/StubAfsdk.cs`）に対して `ColumnExtractor.cs` と `ParallelBatchFetcher.cs` を `/warnaserror+` でコンパイルし、.NET Framework CLR 上で単体テストを実行できる。

```powershell
powershell -ExecutionPolicy Bypass -File .\bridge\AfsdkWrapper.Bridge\tests\run_tests.ps1
```

Linux では Mono（`mcs` と `mono`）で同じテストを実行できる（`-langversion:5` で C# 5 の構文に限ることも確かめる）。

```bash
B=bridge/AfsdkWrapper.Bridge; OUT=$(mktemp -d)
mcs -nologo -langversion:5 -target:library -warnaserror+ -out:$OUT/OSIsoft.AFSDK.dll $B/tests/StubAfsdk.cs
mcs -nologo -langversion:5 -target:library -warnaserror+ -r:$OUT/OSIsoft.AFSDK.dll -out:$OUT/AfsdkWrapper.Bridge.dll $B/ColumnExtractor.cs $B/ParallelBatchFetcher.cs
mcs -nologo -langversion:5 -target:exe -warnaserror+ -r:$OUT/OSIsoft.AFSDK.dll -r:$OUT/AfsdkWrapper.Bridge.dll -r:System.Core.dll -out:$OUT/tests.exe $B/tests/ColumnExtractorTests.cs
(cd $OUT && mono tests.exe)
```
