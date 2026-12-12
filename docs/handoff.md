# セッション引き継ぎ（2026-12-12 時点）

次のセッションの開始時に貼り付ける引き継ぎメッセージ。仕様・方針の正は各 README と docs/ の文書であり、本ファイルは作業の再開に必要な要点と経緯をまとめたもの（内容が食い違う場合は README・docs/ の文書に従う）。

```text
AGENTS.md（または CLAUDE.md）、README.md、CONTRIBUTING.md、docs/usage.md、docs/api.md、docs/data-types.md、docs/large-data-retrieval-design.md、src/afsdk_wrapper/core/README.md（特に「純粋関数」と「Rust 移行」）、crates/afsdk-core/README.md、crates/afsdk-python/README.md、src/afsdk_wrapper/adapters/README.md、fakes/afsdk/README.md、tests/fixtures/README.md を読んでから作業を再開してください。

## 現在の状態（main は #85 まで）
- 疑似 AF SDK（fakes/afsdk）: PI Data Archive（タグ検索・記録値・内挿値・プロット値・サマリー・一括取得・filterExpression）と AF の階層（要素・属性・属性の現在値）。.NET の System 名前空間の疑似（例外クラス・`TimeSpan`・`Convert`・`String`・`List`・`Dictionary`）を含む。#75 で大規模データ取得 Step 2 向け拡張（`PIPagingConfiguration` の全 3 コンストラクター・全プロパティ・読み取り専用 `Error` と `OperationCanceledException` 送出、`ArcMaxCollect` 上限 `[-11091]` 模擬、複数値一括取得の遅延評価 1 回限りイテレーター `OneShotEnumerable`、`on_point_read` 検証フック）、#79 で Step 4 向けの `PIPoint.PlotValues` / `PIPointList.PlotValues` を追加し、#85 で Step 5 向けに期間全体のサマリーの一括取得 `PIPointList.Summary` を追加した
- core（Python 公開 API。実装はすべて Rust）:
  - データ型（列挙型〔`PageType` 含む〕、StatusFlags、DigitalState、PIValue、PointValue(s)、PointColumns、PointSummaries、PointError、ElementInfo、AttributeInfo、AttributeValue、CursorBoundary、ChunkCursorStep など）は PyO3 のクラス（#40〜#42、#65、#76）
  - 純粋関数: quality_from_status、order_results / order_result_indices、時刻と値の変換（utc_seconds、pi_values_from_parts、point_values_from_parts、point_columns_from_parts、point_columns_from_buffers、point_columns_batch_from_buffers など。#43、#60、#65、#66、#81）、AF SDK の列挙型の値との対応（point_type_from_af_value、summary_types_af_value、page_type_af_value など。#45、#76）、パスと引数の検査（parse_element_path / parse_attribute_path / parse_asset_path / check_positive）とサマリーの組み立て（point_summaries_from_parts）（#46）、時間窓分割・カーソル境界重複除去・列スライス／結合（plan_time_windows、advance_chunk_cursor、slice_point_columns、concat_point_columns。#76）
  - Rust: 純粋クレート crates/afsdk-core と PyO3 バインディング crates/afsdk-python（afsdk_wrapper._rust）。Cargo.toml の [profile.release] に thin LTO と codegen-units = 1 を設定
- adapters: PIClient・ResolvedPoints と AFClient。.NET のオブジェクトから値を取り出して core（Rust）に渡すだけの層になった（Rust 移行の段階 1〜3 はすべて済み）。`PIClient` に列指向取得メソッド `recorded_values_columns` / `interpolated_values_columns` を追加（#65）。環境変数 `AFSDK_BRIDGE_DLL`・`load_bridge`・`is_bridge_loaded` によるオプション C# ブリッジ DLL の自動読み込みと、未導入・読み込み失敗時の Python ループへの透過フォールバックを統合（#69）。`adapters/bridge.py` は Buffer Protocol 直接受け渡し → `CopyTo`（`Marshal.Copy`） → `bytes()` の 3 段フォールバックおよび CSR 複数タグ一括パック（`OpenBatchStream`）と有界並列取得パイプライン（`ParallelBatchFetcher`）に対応（#74、#83）。#78 で `PIPagingConfiguration` の柔軟化（`page_type`・`page_size`・`operation_timeout`）・呼び出しごとの生成と `OperationCanceledException` / `AggregateException` 時の `Error` 抽出、`resolve_points` / `ResolvedPoints` 事前解決ハンドル、遅延ストリーミング API（`iter_recorded_values_columns` / `iter_interpolated_values_columns`）、および `ArcMaxCollect` 回避の時間窓 / `chunk_max_count` 自動チャンク分割を実装し、#80 で `plot_values` / `plot_values_columns` / `iter_plot_values_columns` を追加、#83 で列指向 6 メソッドすべてに `max_concurrency: int = 1`（`1..=64`）・CSR 一括取得・有界並列パイプライン連携を統合した
- 高速化（#52）: AF SDK の値から作る PIValue は時刻の datetime を最初の参照で作って保持する（遅延生成）。datetime は afsdk-core の UtcTimestamp::to_civil で暦の日時に分解し、Python の datetime(...) を 1 回呼び出して作る。adapters の to_pi_values は .NET のプロパティの参照を 1 値につき 1 回にした。v0.3.0 でリリースした
- 高速化（#56）: datetime / timedelta からマイクロ秒を求めるときは、エポックとの差を timedelta(microseconds=1) で切り捨て除算して 1 回で求める。timezone.utc の datetime はオフセットの確認と作り直しを省く。Python から PIValue(...) を作る処理が約 1.9 倍速くなった。v0.3.1 でリリースした
- 高速化（#60）: 大量値の変換と PointValues の組み立てを高速化した（UtcTimestamp::check_civil_range による暦分解なしの範囲検査、pi_values_from_parts の PyList 直接走査、point_values_from_parts による再検証の省略、PIValueData の exact 型判定先頭化と String / DigitalState の Box 化、adapters の to_pi_values での組み込み型判定インライン化と連続する同一 Status オブジェクトの Convert.ToInt32 省略、Cargo.toml の thin LTO）。v0.3.2 でリリースした
- 高速化（#61）: PIValue の比較・生成と order_results を高速化した（PIValue.__eq__ の Rust 直接比較による datetime・タプル生成の廃止、PointValue/PointValues/PointSummaries/AttributeValue.__eq__ のタプル生成廃止、datetime/timedelta 判定の exact ファーストパスと intern! による属性名キャッシュ、afsdk_core::order_result_indices と AsciiInsensitive 借用キーによるゼロコピー照合、_rust.order_results への Python ループ統合）。v0.3.2 でリリースした
- 実機計測ツール（#64、#69、#74、#83）: 本物・疑似 AF SDK 両対応のボトルネック内訳計測スクリプト `scripts/benchmark_afsdk.py` と手順 `scripts/README.md` を追加・拡張（単一タグの PI I/O・pythonnet 境界・`Status` の `is` キャッシュヒット率・Rust 組み立て・列指向 Python/C# ブリッジ比較と出力等価性 `bridge_output_equal`・遅延 `datetime` 生成に加え、複数タグ一括取得の `PIPageType.TagCount` / `EventCount`・`--max-concurrency`・`bulk_bridge_csr_batch_ms` 比較、`Byte[]` / `Int64[]` / `Double[]` の Buffer Protocol / `CopyTo` 転送診断 `buffer_probe` に対応）
- 列指向 API（#65、#66）: `PointColumns`（Rust 所有の連続配列 `timestamps_us: i64` / `values: f64` / `qualities: u8` / `flags: u8` を Python Buffer Protocol 経由の読み取り専用 1D `memoryview` としてゼロコピー公開）と `point_columns_from_parts`・`point_columns_from_buffers`（C 連続バッファからの O(1) 一括検証・構築）・`PIClient.recorded_values_columns` / `interpolated_values_columns` を追加。外部依存ゼロのまま NumPy / Arrow 等へゼロコピー受け渡し可能。v0.4.0 でリリースした
- C# ブリッジ実装・統合（#66、#68、#69、#82、#83）: 本物 AF SDK の .NET 境界往復を削減するオプション C# ブリッジ DLL の設計書 `docs/csharp-bridge-design.md`、C# 5 互換実装 `bridge/AfsdkWrapper.Bridge/`（`ColumnExtractor.cs`・`ParallelBatchFetcher.cs`・`.csproj`・`csc.exe` 用 `build.ps1`・公式リファレンス準拠スタブでの C# 単体テスト `tests/run_tests.ps1`）、および `adapters/bridge.py` / `PIClient` による透過統合とフォールバック。#82 で SOH 作業配列による LOH 二重確保削減（10 万件で割当 3.40 MB → 1.82 MB、-46.6%・1.14x 高速化）、`CopyTo`（`Marshal.Copy`）、CSR 複数タグ一括パック（`BatchColumnPackResult` / `BatchColumnReader` / `OpenBatchStream`）、および有界並列取得＋有界キュー＋厳密時間窓順パイプライン（`ParallelBatchFetcher` / `ParallelBatchReader`）を追加し、#83 で `adapters`・`PIClient`・`benchmark_afsdk.py` へ統合した
- 文書とリリースの同梱物（#71）: docs/usage.md に列指向の取得（recorded_values_columns / interpolated_values_columns）・C# ブリッジ DLL の導入・実機での計測の節と zip の中身の表を追加。Release ワークフローは .github/release-files.txt に書いた文書・C# ブリッジのソース（bridge/AfsdkWrapper.Bridge/）・計測スクリプトを、リポジトリと同じフォルダー構成で zip に入れる（v0.5.0 の最初の zip は wheel・README.md・usage.md・リリースノートだけで、build.ps1 などが入っていなかった）
- 文書の構成の見直し（#72）: 利用者向けの文書を docs/ に話題ごとのファイルで置く（usage.md・api.md〔adapters の README から公開 API・例外を移した〕・data-types.md〔core の README からデータ型を移した〕・csharp-bridge-design.md）。各ディレクトリの README は開発者向け（設計・実装方針）にし、索引を CONTRIBUTING.md に置いた（トップの README からは移した）。zip には利用者向けの文書・C# ブリッジ・計測スクリプトだけを入れ、README だけのフォルダーと開発者向けの文書へのリンクをなくした
- 大規模データ取得の要件・設計と Step 1〜4（#73〜#76、#78〜#82、#83）: 莫大なデータ点数（数千万〜数十億点）を効率・安全に取得するための要件・5 層アーキテクチャ・段階的実装計画（Step 1〜4）を `docs/large-data-retrieval-design.md`（開発者向け、zip 同梱外）と各ディレクトリ README に反映（#73）。Step 1（#74。本物環境での実測は未実施）、Step 2（#75・#76・#78）、Step 3（#81・#82・#83）、Step 4（#79・#80）のコード実装はすべて完了し、v0.6.0 でリリースした
- リリース: v0.1.0（2026-12-08、#37）、v0.2.0（2026-12-09、#49。Rust 移行）、v0.3.0（2026-12-09、#54。#52 の高速化）、v0.3.1（2026-12-09、#56 の高速化）、v0.3.2（2026-12-09、#60・#61 の高速化）、v0.4.0（2026-12-10、#64・#65・#66 の列指向 API・実機計測ツール・C# ブリッジ設計）、v0.5.0（2026-12-10、#70。#68・#69 のオプション C# ブリッジ DLL 実装・adapters 透過統合・ベンチマーク拡張）、v0.6.0（2026-12-10、#84。#71〜#83 の大規模データ取得 Step 1〜4・文書整備・C# ブリッジ高度化・有界並列取得）をリリース済み。いずれも Release ワークフロー（#37、#38）で作成し、zip に wheel（_rust.pyd を含む）・RELEASE_NOTES.md・.github/release-files.txt の文書・C# ブリッジソース・計測スクリプトを入れている。main のバージョンは 0.6.0
- テスト: Python 746 件・Rust 40 件・C# ブリッジスタブテスト 15 件。tests/fixtures/core/ の JSON（quality_from_status、order_results、utc_timestamp、af_enum_values、validation、point_columns、point_columns_batch、chunking）を Python と Rust の両方で検証する

## 決定済みの方針
- Rust 優先: .NET に触れない処理はすべて Rust で実装し、adapters には .NET・pythonnet に触れる処理だけを置く（#39。CLAUDE.md・AGENTS.md・core/README.md の「Rust 移行」）
- Rust 化の目的は Python 実装よりも高速にすること。Rust に移す・追加する処理は、移行前の版と同じ入力で処理時間を比べ、速いことを PR 本文に書く。境界のコスト（値ごとの呼び出し、不要な Python のオブジェクトの生成）を減らす（#50）
  - v0.1.0 と v0.2.0 の比較（疑似 AF SDK、Linux・Python 3.13）: AF SDK の値の変換（10 万件）299 ms → 148 ms、recorded_values（10 万件）432 ms → 195 ms、summaries 782 ms → 583 ms、PIValue の生成 1.27 µs → 0.70 µs
  - v0.2.0 の変換 148 ms の内訳は、.NET（疑似）から値を取り出す Python の処理が約 94 ms、Rust の組み立てが約 63 ms。Rust 側の大半は Python の datetime などのオブジェクトの生成（abi3 のため PyO3 の datetime の API を使えず、Python の datetime を呼び出している）
  - #52 で main（v0.2.0 相当）と比べた結果（疑似 AF SDK、Linux・Python 3.13）: to_pi_values（10 万件）110 ms → 56 ms、recorded_values 単一タグ（10 万件）181 ms → 103 ms、一括 10 タグ×1 万件 154 ms → 103 ms。Python から PIValue(...) を作る経路は同等。残りの時間の大部分は .NET（疑似）から値を取り出す Python のループ
  - 時刻の datetime は参照されるまで作らない。範囲の検査は PIValue を作るときに行い、エラーの種類と出る時点は変えない（#52。crates/afsdk-python/README.md）
  - #56 で v0.3.0 と比べた結果（1 回の呼び出し）: PIValue(UTC の datetime) 639 ns → 338 ns、interval_seconds 184 ns → 139 ns、utc_seconds は同等（datetime の引き算が大半）
  - v0.3.0 の AF SDK の値の変換（10 万件、約 51 ms）の内訳は、疑似 AF SDK の .NET の参照が約 30 ms、Rust の組み立てが約 11 ms、adapters の Python のループが約 9 ms。ループはリスト内包表記などに変えても速くならなかった（#56）
  - #60 で v0.3.1（main）と比べた結果（疑似 AF SDK、Windows x64・Python 3.13）: pi_values_from_parts（10 万件）12.0 ms → 9.1 ms（1.32x）、point_values_from_parts（10 万件）12.6 ms → 9.1 ms（1.39x）、to_pi_values（10 万件）70.6 ms → 47.0 ms（1.50x）、recorded_values 単一タグ（10 万件）153.0 ms → 128.6 ms（1.19x）、一括 10 タグ×1 万件 146.9 ms → 124.8 ms（1.18x）
  - #61 で #60（main）と比べた結果（Windows x64・Python 3.13）: PIValue ==（1000 件一致）108.7 µs → 10.5 µs（10.39x）、PIValue ==（1000 件・from_parts 直後の初回比較）0.71 ms → 0.17 ms（4.16x）、order_results（1000 タグ）0.39 ms → 0.16 ms（2.41x）、PIValue(utc_dt, 1.5) 生成 552.7 ns → 462.5 ns（1.19x）、utc_seconds 407.5 ns → 356.9 ns（1.14x）
  - #65 の列指向 API 計測結果（Windows x64・Python 3.13・10 万件）: point_columns_from_parts は純粋 Python（array+bytearray）52.1 ms → 3.35 ms（15.57x）、Rust 組み立ては PointValues 9.31 ms → PointColumns 2.99 ms（3.11x）、10 万件合計 sum は PIValue タプル 4.73 ms → memoryview 1.01 ms（4.67x）、convert（10% Bad 混在）59.9 ms → 49.0 ms（1.22x）
  - #66 のバッファ一括受け口計測結果（Windows x64・Python 3.13・10 万件）: point_columns_from_buffers 0.46 ms（point_values_from_parts 9.40 ms の 20.36x、point_columns_from_parts 3.37 ms の 7.29x）
  - #76 の Step 2 core 計測結果（Linux x64・Python 3.12）: plan_time_windows（8,760 窓）2.09 ms → 1.36 ms（1.54x、`PyNumber_Add`/`PyTuple_New` による高速化）、advance_chunk_cursor（10 万件 `memoryview`・先頭末尾重複 5+5 件）3.1 µs → 0.3 µs（9.89x。重複 1,000+1,000 件では 303.5 µs → 1.6 µs、190.24x）、slice_point_columns（10 万件 `[5:]`）0.69 ms → 0.14 ms（4.96x）、concat_point_columns（10 チャンク×10 万件 = 100 万件）39.22 ms → 14.42 ms（2.72x。純粋 Python array 結合のみ 37.75 ms に対しても 2.55x）
  - #81 の Step 3 PR 1/3 CSR 一括デコード計測結果（Linux x64・Python 3.12）: `point_columns_batch_from_buffers` は 1,000 タグ×100 件（計 10 万件）で 1.45 ms（純粋 Python 63.65 ms 比 43.89x、タグごと `point_columns_from_buffers` 反復 3.60 ms 比 2.48x）、10,000 タグ×10 件（計 10 万件）で 7.67 ms（純粋 Python 98.76 ms 比 12.88x、タグごと反復 28.15 ms 比 3.67x）
  - #83 の `adapters/bridge.py` 転送計測結果（Linux x64・Python 3.12）: 単一タグ 10 万件の Buffer Protocol 非対応配列で `CopyTo`（`ctypes.memmove` 模擬）2.75 ms（`bytes(iter)` 35.57 ms 比 12.9x、Buffer 直接 1.40 ms）、1,000 タグ×100 件の CSR `decode_batch_pack` は Buffer 直接 1.31 ms（1.54x）・`CopyTo` 1.60 ms（1.26x）（タグごと `extract_point_columns` 2.02 ms 比）
  - .NET の呼び出しの回数を減らす案は見送った（#56）。AFValues.GetValueArrays を使っても要素ごとの参照と DateTime の変換が残り、状態の整数化（Convert.ToInt32）は pythonnet 3 が列挙型と int の暗黙の変換を廃止したため省けない。疑似 AF SDK では pythonnet の呼び出しのコストを測れないため、本物の AF SDK がある環境で測ってから判断する（なお #60 では Python のオブジェクト同一性 is だけを使い、連続して同一の Status オブジェクトが返る場合のみ Convert.ToInt32 を省く安全な最適化を入れた）
- adapters に残すもの: .NET のオブジェクトの判定（エラーを包んだ値か、null か）とそれに基づく分岐、.NET のコレクションの選択（elements("") の AF データベース直下など）（#46）
- AF SDK の列挙型の値はリファレンスに記載の数値を Rust に持つ。AF SDK の列挙型は値から列挙型のコンストラクター（AFBoundaryType(値) など）で作る（#45）
- core のデータ型は Python と Rust で 1 対 1 に対応させる。PyO3 のクラスと Enum・dataclass の違いは crates/afsdk-python/README.md
- 本物の AF SDK がある Windows 環境は使えない。pythonnet の挙動は文書で確認できたものだけに依存する（adapters/README.md の「pythonnet の挙動の前提」）
- 疑似 AF SDK の文書で確認できない挙動は暫定の独自仕様とし、fakes/afsdk/README.md の「未確定の事項」に書く。ラッパーは暫定仕様に依存しない
- 機能追加は「疑似 AF SDK（README・実装・テスト）」と「adapters の公開 API」の 2 つの PR に分ける
- filterExpression はラッパーで解釈せず AF SDK にそのまま渡す（#35）
- PR の数を減らすため、docs/handoff.md の更新は作業の PR・リリースの準備の PR に含める（#59）
- AGENTS.md と CLAUDE.md は単独の本文として並存させ、片方を更新したらもう片方も同期する（#25）
- リリースの zip に入れる文書・ファイルは .github/release-files.txt に一覧し、リポジトリと同じフォルダー構成で入れる（文書の間の相対リンクを zip の中で開けるようにするため）。同梱する文書のリンク先が zip にない場合と、README だけのフォルダーを入れた場合は tests/docs/test_release_package.py が失敗する（#71、#72）
- 文書は集約せず分散する。トップの README は概要と利用者向けの文書へのリンク、利用者向けの文書は docs/ の話題ごとのファイル、開発者向けの設計・方針は各ディレクトリの README（索引は CONTRIBUTING.md）。zip に入る文書は開発者向けの文書や GitHub の URL にリンクしない（リリースノートはタグの絶対 URL のまま）（#72。CLAUDE.md・AGENTS.md の「開発の進め方（README 駆動）」）
- C# ブリッジはビルド済みの DLL を配布せず、ソースを zip に入れて利用者が実機でビルドする（OSIsoft.AFSDK.dll がない CI ではビルドできないため。docs/csharp-bridge-design.md の「配布」）（#71）
- 大規模データ取得の方針（#73。詳細は `docs/large-data-retrieval-design.md`）: 外部依存ゼロと Rust 優先を維持し、遅延ストリーミングによる定数メモリ化、`PIPagingConfiguration`（`EventCount` / `TagCount`・`OperationTimeoutOverride`・呼び出しごとの生成と `OperationCanceledException` 時の `Error` 抽出）、`PIPoint` 事前解決、`ArcMaxCollect` 回避の時間窓 / `maxCount` チャンク分割（境界重複除去・結合は Rust）、有界並列 I/O＋複数タグ CSR 一括パック（オプション C# ブリッジ側）、点数削減 API（`PlotValues`）を Step 1〜4 で段階的に導入する

- 大規模データ取得 Step 5 の方針（#85。詳細は `docs/large-data-retrieval-design.md` の 4.5）: 列指向・遅延ストリーミング・分割取得・CSR 一括転送・有界並列を、残りの複数値取得（`Summaries` / `Summary` / `RecordedValuesByCount` / `InterpolatedValuesByCount` / `InterpolatedValuesAtTimes`）に広げる。分割は分割しない呼び出しと同じ結果を保証できる場合だけ提供する（サマリーは区間と窓の境界をそろえ、イベント重み付けでは各窓に 2 区間以上。件数指定の内挿値は分割しない）。1 タグ 1 値の取得（`CurrentValue` など）と AF の属性の値は対象外。PR は「疑似 AF SDK（#85）」と「core・adapters・C# ブリッジ（#85 に積み重ねた PR）」の 2 つに分けた

## 次の作業の候補（未決定）
1. 大規模データ取得 Step 5 の PR 2（core の `PointSummaryColumns`、adapters の `summaries_columns` などの列指向メソッドと `iter_*`、`summary` の一括版の `PIPointList.Summary` 化、C# ブリッジの並列取得）を仕上げてマージする（#85 に積み重ねて作業中）
2. 本物の AF SDK 環境（Windows + `pythonnet`）で `bridge/AfsdkWrapper.Bridge/build.ps1` をビルドし、`scripts/benchmark_afsdk.py --mode real`（単一タグ・複数タグ `--page-type event --max-concurrency 4`・`buffer_probe`・`bridge_output_equal`）を実測する（`docs/csharp-bridge-design.md` §6・`docs/large-data-retrieval-design.md` §7）
3. AF の属性の時系列データ（AFAttribute.Data）や複数属性の一括取得（AFAttributeList）に対応する
4. core に新しい計算処理（時系列の前処理・集計など）を Rust で追加する（どの計算かの要件はユーザーの指定が必要）
5. 本物の AF SDK で動かすときの注意点（暫定仕様に依存しない使い方、確認できていない挙動の一覧）を利用者向けにまとめる

## 注意点
- 作業の PR とリリースの準備の PR には docs/handoff.md の更新も含める（ハンドオーバーだけの PR は作らない。CLAUDE.md の「セッションの引き継ぎ」）
- README を先に更新する。1 PR = 1 目的。PR はドラフトで作り、ユーザーが「マージ」と言ったらスカッシュマージする（ドラフトのままでは API でマージできないため、先に pulls/{n}/ccr/ready_for_review を呼ぶ）
- スカッシュマージの後は、同じ作業ブランチにプッシュすると non-fast-forward になる。このセッションでは強制プッシュが拒否されたため、新しいブランチを main から作る（または git merge -s ours で古いリモートのブランチを取り込む）
- 並行して別のセッションが同じ範囲の作業をすることがある。作業の開始前にオープンの PR（gh api "repos/{owner}/{repo}/pulls?state=open"）を確認する
- Rust を変更したら python -m pip install -e ".[dev]" で拡張を再ビルドしてから pytest を実行する。PR 作成前に Python（pytest / ruff check / ruff format --check / mypy src/ fakes/afsdk/）と Rust（cargo test / cargo clippy --all-targets -- -D warnings / cargo fmt --check）をすべて確認する
- core に関数を追加するときは、Rust（crates/afsdk-core）・バインディング（crates/afsdk-python）・型スタブ（src/afsdk_wrapper/_rust.pyi）・core の再エクスポート（core/*.py と core/__init__.py）・tests/fixtures/core/ の JSON（Rust の tests/fixtures.rs と Python のテストの両方で検証）をそろえる
- 処理時間の比較: 比べたい版（タグなど）を git worktree でスクラッチパッドなどに取り出し、別の仮想環境で pip install -e ".[dev]" してから、同じスクリプトを両方の環境で実行する（疑似 AF SDK は sys.path に <リポジトリ>/fakes/afsdk を加えて import する）。CI の共有ランナーは時間のばらつきが大きいため、計測には使わない。同じ環境でもプロセスごとのばらつきが大きい（±15% 程度）ため、timeit の repeat の最小値を取り、2 つの版を交互に複数回実行して比べる（#52）
- リリースは CLAUDE.md の手順どおり、バージョン更新とリリースノートの PR をマージしてから gh api -X POST repos/{owner}/{repo}/actions/workflows/release.yml/dispatches -f ref=main で実行し、実行結果・タグ・Release・zip の中身を確認する
- docs/usage.md を変えたら tests/docs/test_usage_guide.py が出力例を照合する（出力例のバックスラッシュの数に注意）
- 利用者向けの文書を追加・移動したら .github/release-files.txt も更新する（tests/docs/test_release_package.py がリンク切れを検査する）
- AF SDK の文書は docs-be.aveva.com/api/bundle/af-sdk/page/html/<ページID>.htm の JSON（topic_html）で取得できる（例: T_OSIsoft_AF_PI_PIPointType、M_OSIsoft_AF_Asset_AFAttribute_GetValue）
- PI Server などほかの文書は docs-be.aveva.com/api/search?q=... で検索し、/api/bundle/<bundle>/page/<id>.html で取得する
- pythonnet.github.io は名前解決できないため、raw.githubusercontent.com/pythonnet/pythonnet/master/ のファイルを読む
- 疑似 AF SDK の循環 import を避けるため、OSIsoft.AF・OSIsoft.AF.Asset・OSIsoft.AF.PI では afsdk_fake のモジュールを関数の中で import している（afsdk_fake.net と afsdk_fake.exceptions は除く）
```
