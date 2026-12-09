# afsdk-python（PyO3 / maturin バインディング）

[crates/afsdk-core/](../afsdk-core/README.md) の純粋な Rust 実装を Python の内部拡張モジュール `afsdk_wrapper._rust` として公開する薄いバインディング層。

## 方針

- ドメインロジックを持たず、型変換・エラー変換と `afsdk-core` への委譲のみを行う
- `afsdk_wrapper._rust` は内部モジュールとし、利用者は引き続き `afsdk_wrapper.core` の公開 API を使う
- `order_result_indices` はタグ名の照合・並べ替え・`NOT_FOUND` 生成を `afsdk_core::order_results` に委譲し、一致した要素は元の列のインデックスで返す（FFI をまたぐ `PIValue` の複製を避け、重複要求時のオブジェクト同一性を維持するため）
- `pyo3/extension-module` 機能は `pyproject.toml` の `[tool.maturin]` から有効化する（既定では無効にし、リポジトリルートでの `cargo test` / `cargo clippy --all-targets` がリンクエラーなく通るようにする）

## 公開するクラス（列挙型）

`afsdk_core` の列挙型を PyO3 のクラスとして公開し、`afsdk_wrapper.core` から再エクスポートする（`Quality`、`PointType`、`SummaryType`、`PointErrorKind`、`CalculationBasis`、`TimestampCalculation`、`BoundaryType`、`RetrievalMode`）。`src/enums.rs` のマクロで `afsdk_core` の列挙型との相互変換と一緒に定義する。

Python の `enum.Enum` と同じように使える。

- メンバーはクラス属性（`Quality.GOOD`）。Rust から返した値も同じオブジェクトになるため `is` で比べられる
- `name`（`"GOOD"`）・`value`（`"good"`）属性、値からの生成（`Quality("good")`。該当しなければ `ValueError`）
- repr は `<Quality.GOOD: 'good'>`、str は `Quality.GOOD`
- 不変（属性を変更すると `AttributeError`）・ハッシュ可能（`dict` のキーや `frozenset` に使える）。`__module__` は `afsdk_wrapper.core`

`enum.Enum` との違い（ラッパーの公開 API・テストでは使っていない）:

- クラスの反復（`list(Quality)`）はできない
- 値から生成したメンバー（`Quality("good")`）は `==` では等しいが、`is` では `Quality.GOOD` と同一にならない（比較は `==` を使う）
- `isinstance(member, enum.Enum)` は偽

## 公開する内部関数（`afsdk_wrapper._rust`）

型定義は [src/afsdk_wrapper/_rust.pyi](../../src/afsdk_wrapper/_rust.pyi) に置く。

| 関数 | 役割 |
| --- | --- |
| `quality_from_status(status: int) -> tuple[Quality, bool, bool]` | `afsdk_core::quality_from_status` を呼び出し、`(quality, substituted, annotated)` を返す。`CoreError::InvalidArgument` は `ValueError` に変換する |
| `order_result_indices(requested: Sequence[str], result_names: Sequence[str]) -> list[int \| tuple[str, PointErrorKind, str]]` | `afsdk_core::order_results` で照合・並べ替えを行い、一致した場合は `result_names` のインデックス（`int`）、存在しない場合は `(point_name, kind, message)` を返す |

## ビルド・検証

`pyproject.toml` のビルドバックエンドに `maturin` を使用するため、通常の editable インストールで拡張モジュールがビルドされる。

```bash
python -m pip install -e ".[dev]"
python -m pytest
cargo test
cargo clippy --all-targets -- -D warnings
cargo fmt --check
```
