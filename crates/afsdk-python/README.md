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

## 公開するクラス（データ型）

文字列・真偽値・列挙型だけを持つ core のデータ型を PyO3 のクラス（`#[pyclass(frozen, eq, hash, get_all)]`）として公開し、`afsdk_wrapper.core` から再エクスポートする（`StatusFlags`、`DigitalState`、`PointInfo`、`ElementInfo`、`AttributeInfo`、`PointError`。`src/records.rs`）。`StatusFlags` と `PointError` は `afsdk_core` の同名の型から変換できる。

Python の `@dataclass(frozen=True)` と同じように使える。

- 位置引数・キーワード引数による生成（`DigitalState("No Data", 248)` / `DigitalState(name="No Data", code=248)`）と属性の参照
- `==` / `hash`、不変（属性を変更すると `AttributeError`）、`__module__` は `afsdk_wrapper.core`
- repr は dataclass と同じ形式（`DigitalState(name='No Data', code=248)`。値は Python の `repr` で表す）
- `__match_args__`（`match` 文のクラスパターン）

`dataclasses` との違い（ラッパーの公開 API・テストでは使っていない）:

- 生成時にフィールドの型を検査し、異なる型は `TypeError`（dataclass は検査しない）
- `dataclasses.fields` / `replace` / `asdict` は使えない（`dataclasses.is_dataclass` は偽）

## 公開する内部関数（`afsdk_wrapper._rust`）

型定義は [src/afsdk_wrapper/_rust.pyi](../../src/afsdk_wrapper/_rust.pyi) に置く。

| 関数 | 役割 |
| --- | --- |
| `quality_from_status(status: int) -> StatusFlags` | `afsdk_core::quality_from_status` を呼び出し、`StatusFlags` を返す。`CoreError::InvalidArgument` は `ValueError` に変換する |
| `order_result_indices(requested: Sequence[str], result_names: Sequence[str]) -> list[int \| PointError]` | `afsdk_core::order_results` で照合・並べ替えを行い、一致した場合は `result_names` のインデックス（`int`）、存在しない場合は `PointError`（`kind=NOT_FOUND`）を返す |

## ビルド・検証

`pyproject.toml` のビルドバックエンドに `maturin` を使用するため、通常の editable インストールで拡張モジュールがビルドされる。

```bash
python -m pip install -e ".[dev]"
python -m pytest
cargo test
cargo clippy --all-targets -- -D warnings
cargo fmt --check
```
