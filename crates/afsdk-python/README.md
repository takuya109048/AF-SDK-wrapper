# afsdk-python（PyO3 / maturin バインディング）

[crates/afsdk-core/](../afsdk-core/README.md) の純粋な Rust 実装を Python の内部拡張モジュール `afsdk_wrapper._rust` として公開する薄いバインディング層。

## 方針

- ドメインロジックを持たず、型変換・エラー変換と `afsdk-core` への委譲のみを行う
- `afsdk_wrapper._rust` は内部モジュールとし、利用者は引き続き `afsdk_wrapper.core` の公開 API を使う
- `order_result_indices` はタグ名の照合・並べ替え・`NOT_FOUND` 生成を `afsdk_core::order_results` に委譲し、一致した要素は元の列のインデックスで返す（FFI をまたぐ `PIValue` の複製を避け、重複要求時のオブジェクト同一性を維持するため）
- `pyo3/extension-module` 機能は `pyproject.toml` の `[tool.maturin]` から有効化する（既定では無効にし、リポジトリルートでの `cargo test` / `cargo clippy --all-targets` がリンクエラーなく通るようにする）

## 公開する内部関数（`afsdk_wrapper._rust`）

型定義は [src/afsdk_wrapper/_rust.pyi](../../src/afsdk_wrapper/_rust.pyi) に置く。

| 関数 | 役割 |
| --- | --- |
| `quality_from_status(status: int) -> tuple[str, bool, bool]` | `afsdk_core::quality_from_status` を呼び出し、`(quality, substituted, annotated)` を返す。`CoreError::InvalidArgument` は `ValueError` に変換する |
| `order_result_indices(requested: Sequence[str], result_names: Sequence[str]) -> list[int \| tuple[str, str, str]]` | `afsdk_core::order_results` で照合・並べ替えを行い、一致した場合は `result_names` のインデックス（`int`）、存在しない場合は `(point_name, kind, message)` を返す |

## ビルド・検証

`pyproject.toml` のビルドバックエンドに `maturin` を使用するため、通常の editable インストールで拡張モジュールがビルドされる。

```bash
python -m pip install -e ".[dev]"
python -m pytest
cargo test
cargo clippy --all-targets -- -D warnings
cargo fmt --check
```
