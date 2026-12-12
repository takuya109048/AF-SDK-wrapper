# 開発者向けガイド

AF-SDK-wrapper の開発に参加するための索引。概要と利用者向けの文書は [README.md](README.md) を参照。開発ルール（コマンド、コーディング規約、テスト方針、Git 運用、リリースの手順）は [AGENTS.md](AGENTS.md) / [CLAUDE.md](CLAUDE.md) に記載する。

## 文書の構成

利用者向けの文書は `docs/` に話題ごとのファイルで置き、[README.md](README.md) からリンクする（リリースの zip にも入る）。開発者向けの要件・設計方針は関係するディレクトリの `README.md` に分散して記載し、本ファイルから辿る（zip には入れない）。文書の置き場所とリンクの決まりは [AGENTS.md](AGENTS.md) / [CLAUDE.md](CLAUDE.md) の「開発の進め方（README 駆動）」。

## パッケージ構成

| パス | 内容 |
| --- | --- |
| `src/afsdk_wrapper/core/` | データ型・純粋な処理の Python の窓口（Rust 実装を公開する） |
| `crates/afsdk-core/` | データ型・純粋な処理の Rust 実装 |
| `crates/afsdk-python/` | `afsdk-core` の PyO3 / maturin バインディング（`afsdk_wrapper._rust`） |
| `src/afsdk_wrapper/adapters/` | AF SDK（.NET）との連携（.NET に触れる処理だけを置く I/O 層） |
| `fakes/afsdk/` | 疑似 AF SDK（開発・テスト用） |
| `tests/` | 仕様テスト、`tests/fixtures/` に言語非依存のテストデータ |
| `bridge/AfsdkWrapper.Bridge/` | オプション C# ブリッジ DLL のソース |
| `scripts/` | 実機計測スクリプト |
| `docs/` | 利用者向けの文書、引き継ぎ（`handoff.md`）、リリースノート（`releases/`） |

## 開発者向けの文書

| 対象 | 内容 | ドキュメント |
| --- | --- | --- |
| core | 純粋関数の仕様、Rust 移行方針 | [src/afsdk_wrapper/core/README.md](src/afsdk_wrapper/core/README.md) |
| core（Rust） | Rust クレート `afsdk-core` の構成・型対応・検証コマンド | [crates/afsdk-core/README.md](crates/afsdk-core/README.md) |
| PyO3 バインディング | `afsdk-python` の構成・内部 API・ビルド方法 | [crates/afsdk-python/README.md](crates/afsdk-python/README.md) |
| adapters | AF SDK との連携方針、公開 API の実装、変換関数、pythonnet の挙動の前提 | [src/afsdk_wrapper/adapters/README.md](src/afsdk_wrapper/adapters/README.md) |
| 疑似 AF SDK | 再現範囲、リファレンスとの対応、未確定の事項 | [fakes/afsdk/README.md](fakes/afsdk/README.md) |
| テストデータ | 言語非依存の入出力データ形式 | [tests/fixtures/README.md](tests/fixtures/README.md) |
| 大規模データ取得設計 | 莫大なデータ点数を効率取得するための要件・5 層設計・段階的実装計画 | [docs/large-data-retrieval-design.md](docs/large-data-retrieval-design.md) |
| 引き継ぎ | セッション間の作業引き継ぎメッセージ（現在の状態・次の作業の候補） | [docs/handoff.md](docs/handoff.md) |
| リリースノート | 各バージョンのリリースノート | [docs/releases/](docs/releases/) |

## CI とリリース

- CI: GitHub Actions（[.github/workflows/ci.yml](.github/workflows/ci.yml)）が、PR と `main` への push で Linux 上の Python（3.12 / 3.13: maturin ビルド・`pytest`・`ruff check`・`ruff format --check`・`mypy src/ fakes/afsdk/ scripts/`）・Rust（`cargo test`・`cargo clippy --all-targets -- -D warnings`・`cargo fmt --check`）および Windows 上の C# ブリッジスタブテスト（`bridge/AfsdkWrapper.Bridge/tests/run_tests.ps1`）を実行する
- リリース: [.github/workflows/release.yml](.github/workflows/release.yml) を `main` で手動実行（Actions の「Release」→「Run workflow」）すると、Windows（x64）用の wheel ビルド・スモークテスト・C# ブリッジスタブテストを実行し、配布に必要なもの（wheel、リリースノート、[.github/release-files.txt](.github/release-files.txt) に書いた利用者向けの文書・C# ブリッジのソース・計測スクリプト）だけを `afsdk-wrapper-vX.Y.Z-win_amd64.zip` にまとめ、`pyproject.toml` のバージョン `vX.Y.Z` のタグと GitHub Release を作成して添付する（`attach_to_existing` を有効にすると、対象タグをチェックアウトしてビルドし直し、作成済みの Release に zip を添付し直す）。本文は事前に [docs/releases/](docs/releases/) に `vX.Y.Z.md` として PR で追加しておく（`main` 以外での実行・同じタグがある場合・本文がない場合は失敗する）
