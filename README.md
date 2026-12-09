# AF-SDK-wrapper

AVEVA PI AF SDK を Python から扱うためのラッパーライブラリ。

> ステータス: 初期開発段階（疑似 AF SDK・ラッパー本体・core の Rust 実装および PyO3 連携が稼働中）

## 概要

- **目的**: AF SDK（.NET）へのアクセスを Python から簡潔かつ型安全に行えるようにする
- **Rust 優先**: AF SDK（.NET）の呼び出しなど Rust で実装できない部分だけを Python（pythonnet 経由の I/O 層 adapters）に置き、それ以外のデータ型・変換・検査・計算はすべて Rust（PyO3 拡張モジュール）で実装する。Rust 化の目的は Python 実装よりも高速にすること。既存の Python 実装は段階的に Rust へ移す
- **検証環境**: 本物の AF SDK はリポジトリ・開発環境に含まれないため、リファレンスに基づいて作成する疑似 AF SDK に対して開発・テストを行う

## アーキテクチャ

```
AF SDK (.NET) ── pythonnet ── adapters/（Python：接続・データ取得）
                                   │ 独自のデータ型で受け渡し
                                   ▼
                              core/（Python の窓口 ── PyO3 ── afsdk-core (Rust)：データ型・純粋な処理）
```

- `core/` は AF SDK の型に依存せず、独自のデータ型のみを扱う
- 開発・テスト時は adapters の接続先を疑似 AF SDK に差し替える

## パッケージ構成

| パス | 内容 |
| --- | --- |
| `src/afsdk_wrapper/core/` | データ型・純粋な処理の Python の窓口（Rust 実装を公開する） |
| `crates/afsdk-core/` | データ型・純粋な処理の Rust 実装 |
| `crates/afsdk-python/` | `afsdk-core` の PyO3 / maturin バインディング（`afsdk_wrapper._rust`） |
| `src/afsdk_wrapper/adapters/` | AF SDK（.NET）との連携（.NET に触れる処理だけを置く I/O 層） |
| `fakes/afsdk/` | 疑似 AF SDK（開発・テスト用） |
| `tests/` | 仕様テスト、`tests/fixtures/` に言語非依存のテストデータ |

- import 名: `afsdk_wrapper`（配布名: `afsdk-wrapper`）
- Python 3.12 以上（ソースからのビルドには Rust ツールチェーンが必要）

## ドキュメント

要件・設計方針の詳細は、関係するディレクトリの `README.md` に記載する。本 README には概要とリンクのみを記載する。

| 対象 | 内容 | ドキュメント |
| --- | --- | --- |
| 使い方 | インストール（リリースの zip の中身）、接続、値・サマリーの取得、一括取得の結果とエラーの扱い、列指向の取得、C# ブリッジ DLL の導入、実機での計測（例は疑似 AF SDK で実行して検証） | [docs/usage.md](docs/usage.md) |
| core | データ型・純粋関数の仕様、Rust 移行方針 | [src/afsdk_wrapper/core/README.md](src/afsdk_wrapper/core/README.md) |
| core（Rust） | Rust クレート `afsdk-core` の構成・型対応・検証コマンド | [crates/afsdk-core/README.md](crates/afsdk-core/README.md) |
| PyO3 バインディング | `afsdk-python` の構成・内部 API・ビルド方法 | [crates/afsdk-python/README.md](crates/afsdk-python/README.md) |
| adapters | AF SDK との連携方針、公開 API（`PIClient`）、例外 | [src/afsdk_wrapper/adapters/README.md](src/afsdk_wrapper/adapters/README.md) |
| 疑似 AF SDK | 再現範囲、リファレンスとの対応 | [fakes/afsdk/README.md](fakes/afsdk/README.md) |
| テストデータ | 言語非依存の入出力データ形式 | [tests/fixtures/README.md](tests/fixtures/README.md) |
| 実機計測スクリプト | 本物・疑似 AF SDK でのボトルネック内訳計測ツールと手順 | [scripts/README.md](scripts/README.md) |
| C# ブリッジ設計 | 本物 AF SDK の .NET 境界往復を O(1) 化するオプション C# ブリッジ DLL の設計 | [docs/csharp-bridge-design.md](docs/csharp-bridge-design.md) |
| C# ブリッジ実装 | オプション C# ブリッジ DLL（`AfsdkWrapper.Bridge`）のソース・ビルド・ローカル検証手順 | [bridge/AfsdkWrapper.Bridge/README.md](bridge/AfsdkWrapper.Bridge/README.md) |
| 引き継ぎ | セッション間の作業引き継ぎメッセージ（現在の状態・次の作業の候補） | [docs/handoff.md](docs/handoff.md) |

## リファレンス

- [AVEVA PI AF SDK 公式ドキュメント](https://docs.aveva.com/bundle/af-sdk/page/html/af-sdk-overview.htm)

## 開発者向け

開発ルール（コマンド、コーディング規約、テスト方針、Git 運用）は [AGENTS.md](AGENTS.md) / [CLAUDE.md](CLAUDE.md) を参照。

- CI: GitHub Actions（[.github/workflows/ci.yml](.github/workflows/ci.yml)）が、PR と `main` への push で Python（3.12 / 3.13: maturin ビルド・`pytest`・`ruff check`・`ruff format --check`・`mypy`）および Rust（`cargo test`・`cargo clippy`・`cargo fmt --check`）を実行する。疑似 AF SDK で検証するため、Linux のみで実行する
- リリース: [.github/workflows/release.yml](.github/workflows/release.yml) を `main` で手動実行（Actions の「Release」→「Run workflow」）すると、Windows（x64）用の wheel をビルドし、配布に必要なもの（wheel、リリースノート、[.github/release-files.txt](.github/release-files.txt) に書いた利用者向けの文書・C# ブリッジのソース・計測スクリプト）だけを `afsdk-wrapper-vX.Y.Z-win_amd64.zip` にまとめ、`pyproject.toml` のバージョン `vX.Y.Z` のタグと GitHub Release を作成して添付する（`attach_to_existing` を有効にすると、作成済みの Release に zip を添付し直す）。本文は事前に [docs/releases/](docs/releases/) に `vX.Y.Z.md` として PR で追加しておく（同じタグがある場合・本文がない場合は失敗する）
