# AGENTS.md

## プロジェクト概要
- 本リポジトリは AVEVA PI AF SDK の Python ラッパーである。Rust で実装できない部分（AF SDK（.NET）の読み込み・呼び出しと pythonnet での .NET の型の扱い）だけを Python の薄い層（adapters）に置き、それ以外（データ型、変換・検査・計算・結果の組み立てなどの純粋な処理）はすべて Rust で実装して PyO3 で Python に公開する（Rust 優先）
- Rust 化の目的は、Python 実装よりも処理を高速にすることである。Rust に移す・追加する処理は、Python 実装（移行前の版）より速いことを計測で確認し、結果を PR 本文に記載する。速くならない設計（値ごとに Python と Rust の間を呼び出す、不要な Python のオブジェクトを作るなど）は避け、値を列でまとめて渡すなど境界のコストを減らす
- 既存の Python 実装は段階的に Rust へ移す（移行の計画と状況は `src/afsdk_wrapper/core/README.md` の「Rust 移行」）。新しい処理は、.NET に触れないものを Python で実装しない
- 本物の AF SDK はリポジトリ・開発環境に存在しないため、開発・テストはリファレンスに基づいて作成した疑似 AF SDK に対して行う
- Python 3.12+ / パッケージ管理: `pip`（仮想環境 `.venv` を使用、設定は `pyproject.toml` に集約）

## リファレンス
- AVEVA PI AF SDK 公式ドキュメント: https://docs.aveva.com/bundle/af-sdk/page/html/af-sdk-overview.htm
- AF SDK のクラス・メソッド・挙動に関わる実装や命名は上記リファレンスを一次情報として確認し、推測で API 仕様を補完しないこと
- リファレンスと異なる設計（ラップ方法の変更・機能の省略など）を採用する場合は、その理由をコードコメントまたは PR 本文に明記すること

## 開発の進め方（README 駆動）
- 要件定義・設計方針は README と `docs/` の文書（以下「README など」）を正とし、実装はその記載に基づいて行う
- 文書は 1 か所に集約せず、話題ごとに分散して記載する（同じ内容を複数箇所に重複して書かず、リンクする）
  - トップの `README.md`: 概要と利用者向けの文書へのリンクのみ
  - 利用者向けの文書（使い方 `docs/usage.md`、公開 API `docs/api.md`、データ型 `docs/data-types.md` など）: `docs/` に話題ごとのファイルで置く
  - 開発者向けの要件・設計方針（実装方針、Rust の構成、疑似 AF SDK、テストデータなど）: 関係するディレクトリの `README.md` に置き、`CONTRIBUTING.md` の索引から辿る
- リリースの zip には利用者向けの文書だけを、`.github/release-files.txt` に書いてリポジトリと同じフォルダー構成で入れる。zip に入る文書は zip に入る文書だけにリンクする（開発者向けの文書・GitHub の URL へのリンクにしない。必要ならパスを文字で書く。ただしリリースノートは GitHub の Release の本文にもなるため、下記「リリースの手順」のとおりタグの絶対 URL でリンクする）。README だけのフォルダーは zip に入れない（`tests/docs/test_release_package.py` が検査する）
- 作業前に、変更対象のディレクトリとその上位ディレクトリの README、関係する `docs/` の文書を確認する
- 要件・方針を追加・変更する場合は、先に該当する README など（必要に応じてトップの概要・リンク、`CONTRIBUTING.md` の索引）を更新してから実装を変更する（文書と実装の変更は同じ PR に含める）
- README などに未記載の要件・判断が必要になった場合や、文書と実装の食い違いに気づいた場合は、実装を進める前に文書へ反映する（判断の進め方は「ユーザーへの質問」に従う）

## ユーザーへの質問
- ユーザーへの応答・報告・質問は日本語で行う（コード中の識別子・コマンド・ログはそのまま）
- 判断が必要な事項に推奨案がある場合は、質問せずに推奨案で進める。採用した判断と、ほかの選択肢・選んだ理由を PR 本文に記載する（ユーザーはレビューとマージの判断で確認する）
- 推奨案を 1 つに決められない場合、決定済みの方針（README・本ファイル）を覆す場合、取り消しが難しい操作（マージ、リリース、強制プッシュなど）の場合は、ユーザーに質問する
- ユーザーに質問・確認する際は、必ず選択肢形式（選択肢を提示できるツールがある場合はそれを使用）で提示する

## セッションの引き継ぎ
- セッションの開始時に、README に加えて `docs/handoff.md`（前のセッションからの引き継ぎメッセージ）を読み、作業の状態と次の作業の候補を把握する。内容が README と食い違う場合は README に従う
- 作業の PR（機能・修正・高速化・リリースの準備など）には、その PR で変わる `docs/handoff.md` の記載（現在の状態・決定済みの方針・次の作業の候補など）の更新を含める。マージされた後の状態で書き、PR の番号は作成後に追記する。ハンドオーバーの更新だけの PR は作らない（PR の数を増やさないため）
- ユーザーから次のセッションへの引き継ぎを求められたら、`docs/handoff.md` を最新の状態に書き換える。マージ前の作業の PR があればその PR に含め、なければ単独の PR にする（マージはユーザーの指示を待つ）
- `docs/handoff.md` には、冒頭の説明とタイトルの日付に続けて、貼り付けて使えるメッセージをコードブロックで記載する。メッセージには次の項目を含める
  - 最初に読むファイル（本ファイルと関係する README・`docs/` の文書）
  - 現在の状態（main に入っている最新の PR、実装済みの範囲、テスト件数）
  - 決定済みの方針（このセッションで決めたことと、その PR）
  - 次の作業の候補（ユーザーが未決定なら「未決定」と明記する）
  - 注意点（作業の進め方、文書の取得方法など、次のセッションで迷いやすい点）
- 詳細な仕様・方針は README に書き、`docs/handoff.md` には要点とリンク先だけを書く（README の内容を重複させない）

## コマンド（検証ループ）
コマンドは必ず仮想環境（`.venv`）経由で実行し、変更後は対象テストと静的チェックを実行すること。

```bash
# 依存関係のインストール
python -m pip install -e ".[dev]"

# テスト実行（開発中は単一ファイル／テスト指定を優先）
python -m pytest tests/path/to/test_file.py -k "test_name"
python -m pytest

# Lint / フォーマット
python -m ruff check --fix .
python -m ruff format .

# 型チェック
python -m mypy src/ fakes/afsdk/ scripts/

# Rust（crates/）
cargo test
cargo clippy --all-targets -- -D warnings
cargo fmt --check
```

## アーキテクチャと境界（Rust 優先）
- `crates/afsdk-core/`: データ型と純粋な処理の Rust 実装（I/O・ランタイム外部依存禁止）。仕様は README と `tests/fixtures/` の言語非依存データで定める
- `crates/afsdk-python/`: `afsdk-core` を `afsdk_wrapper._rust` として公開する薄い PyO3 バインディング層（ドメインロジックを持たない）
- `src/afsdk_wrapper/core/`: Rust 実装（`afsdk_wrapper._rust`）を公開する Python の窓口（再エクスポート・型スタブ）。移行が済むまでは Python の実装が残る
- `src/afsdk_wrapper/adapters/`: AF SDK（.NET）に触れる処理だけを置く薄い I/O 層。.NET のオブジェクトから値を取り出して Rust に渡し、Rust の結果を返す。.NET に触れない変換・検査・組み立ては Rust に置く
- `fakes/afsdk/`（疑似 AF SDK）は開発・テスト専用のため Python のままとする
- `tests/`: 公開インターフェース経由の仕様テスト、および `tests/fixtures/` に言語非依存の入出力テストデータを配置
- `core/` から `adapters/` へのインポートは禁止し、層間の受け渡しは明示的なデータ型のみで行う

## コーディング規約（Rust への写像しやすさを重視）
- 型定義: すべての関数・データ構造に厳格な型ヒントを付与し、`Any` は原則禁止とする
- データ構造: 不変な値オブジェクト（`@dataclass(frozen=True)`, `Enum`）を基本とし、可変状態の共有を避ける
- 動的機能の禁止: モンキーパッチ、動的属性追加（`setattr` / `__getattr__`）、多重継承、メタクラスは使用しない
- エラー設計: 裸の `except Exception:` を禁止し、失敗しうる境界は Rust の `Result<T, E>` に対応づけられる明確なドメイン例外に集約する
- パス操作: `os.path` ではなく `pathlib.Path` を使用する
- 設定・シークレット: 環境変数から読み込み、コードにハードコードしない

## テスト方針（Rust 移行時の等価性検証を兼ねる）
- Rust に移す・追加する処理は、仕様テストに加えて、Python 実装（移行前の版）と同じ入力での処理時間を比較する（計測の条件と結果は PR 本文に記載する）
- 内部実装のモックに依存するテストより、公開インターフェース・入出力ベースの仕様テスト（ゴールデンテスト）を優先する
- 新機能追加時は、正常系に加えて境界値・エラー系（空入力・エンコーディング・ソート順・浮動小数点誤差など言語差が出やすい箇所）のテストを追加する
- バグ修正時は、先にバグを再現する失敗テストを書いてから修正する
- 単体テストでは外部ネットワークや実ファイルに依存させず、`tmp_path` や `monkeypatch` で分離する
- 既存テストが失敗した場合、仕様変更でない限りテスト側を緩めず実装を修正する
- PR 作成前に `python -m pytest`・`python -m ruff check .`・`python -m ruff format --check .`・`python -m mypy src/ fakes/afsdk/ scripts/`・`cargo test`・`cargo clippy --all-targets -- -D warnings`・`cargo fmt --check` がすべて通ることを確認する

## Git・PR・リリース運用
- ブランチ: GitHub Flow（`main` への直接コミット禁止）。作業開始前に `feat/`・`fix/`・`refactor/`・`docs/`・`chore/` でブランチを切る
- PR: 1 PR = 1 目的で小さく保つ。タイトルは Conventional Commits（`feat:`, `fix:`, `refactor:`, `docs:`, `chore:`）を使用し、本文に変更概要と検証結果を記載する
- マージ: Squash and merge を基本とする（`gh pr merge` や `git push --force` は明示的な指示なしに実行しない）
- リリース: Semantic Versioning（`vX.Y.Z`）、バージョン定義は `pyproject.toml` に一本化する。バージョン更新・タグ作成・タグ push・リリース公開は明示的な指示があるまで実行しない
- リリースの手順（タグと GitHub Release は手動で作らず、Release ワークフローで作る）
  1. PR で `pyproject.toml` のバージョンを上げ（Rust クレートの `Cargo.toml` の `version` も同じ値にそろえる）、リリースノート `docs/releases/vX.Y.Z.md` を追加する（リンクはタグ `vX.Y.Z` 時点のファイルを指す絶対 URL にする）。同じ PR で `docs/handoff.md` をリリース後の状態に更新する。zip に入れる文書・ファイルを追加・変更した場合は `.github/release-files.txt` も更新する
  2. PR のマージ後、`.github/workflows/release.yml` を `main` で実行する（Actions の「Release」→「Run workflow」、または `gh api -X POST repos/{owner}/{repo}/actions/workflows/release.yml/dispatches -f ref=main`）。ワークフローが Windows（x64）用の wheel をビルドし、配布に必要なもの（wheel、リリースノート、`.github/release-files.txt` に書いた文書など）だけを zip にまとめ、`pyproject.toml` のバージョンのタグと GitHub Release を GitHub Actions のボットで作成して zip を添付する
  - 作成済みの Release に zip を添付し直す場合は、入力 `attach_to_existing` を有効にして実行する（`-f "inputs[attach_to_existing]=true"`）
  3. ワークフローの実行結果、タグ、GitHub Release を確認してユーザーに報告する
  - クラウドの Claude Code セッションでは GitHub Release の作成とタグの push が拒否されるため、必ずワークフローを使う

## 注意点（Gotchas）
- グローバルの Python 環境には `pip install` しないこと（必ず `.venv` 内で実行）
- 依存関係を追加したら `pyproject.toml` も同時に更新すること
- `CLAUDE.md` を更新する際は `AGENTS.md` も同様に更新すること（逆も同様。ツール固有の記述を除き内容を同期させる）
- Python 固有の表現に依存し Rust 化が困難になる設計に気づいた場合は、実装前に指摘・提案すること
