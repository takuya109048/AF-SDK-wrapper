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
- 開発・テスト時は adapters の接続先を疑似 AF SDK に差し替える（リポジトリの `fakes/afsdk/`）

## 動作環境

- Windows と AF SDK（PI AF Client）、Python 3.12 以上
- import 名: `afsdk_wrapper`（配布名: `afsdk-wrapper`）。[GitHub Releases](https://github.com/takuya109048/AF-SDK-wrapper/releases) の zip に入っている Windows（x64）用の wheel をインストールする（ソースからのビルドには Rust ツールチェーンが必要）

## ドキュメント

利用者向けの文書は `docs/` に話題ごとに分けて置く。本 README には概要とリンクのみを記載する。以下の文書はリリースの zip にも同じフォルダー構成で入っている。

| 対象 | 内容 | ドキュメント |
| --- | --- | --- |
| 使い方 | インストール（リリースの zip の中身）、接続、値・サマリーの取得、一括取得の結果とエラーの扱い、列指向・遅延ストリーミング・プロット値・Parquet 書き出しとチェックポイント再開、C# ブリッジ DLL の導入、実機での計測（例は疑似 AF SDK で実行して検証） | [docs/usage.md](docs/usage.md) |
| 公開 API | AF SDK の読み込み、`PIClient`・`AFClient` のメソッド、時刻と間隔の指定、例外 | [docs/api.md](docs/api.md) |
| データ型 | `PIValue`・`PointValues`・`PointColumns` などの戻り値のデータ型 | [docs/data-types.md](docs/data-types.md) |
| C# ブリッジ設計 | 本物 AF SDK の .NET 境界往復を O(1) 化するオプション C# ブリッジ DLL の設計 | [docs/csharp-bridge-design.md](docs/csharp-bridge-design.md) |
| C# ブリッジのビルド | オプション C# ブリッジ DLL（`AfsdkWrapper.Bridge`）のソース・ビルド・ローカル検証手順 | [bridge/AfsdkWrapper.Bridge/README.md](bridge/AfsdkWrapper.Bridge/README.md) |
| 実機計測スクリプト | 本物・疑似 AF SDK でのボトルネック内訳計測ツールと手順 | [scripts/README.md](scripts/README.md) |

## リファレンス

- [AVEVA PI AF SDK 公式ドキュメント](https://docs.aveva.com/bundle/af-sdk/page/html/af-sdk-overview.htm)

## 開発者向け

開発に参加する場合は、リポジトリの `CONTRIBUTING.md`（開発者向けの文書の索引、CI、リリースの手順）と `AGENTS.md` / `CLAUDE.md`（開発ルール）を参照。これらと各ディレクトリの `README.md`（設計・実装方針）はリリースの zip には入れない。
