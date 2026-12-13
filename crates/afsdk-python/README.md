# afsdk-python（PyO3 / maturin バインディング）

[crates/afsdk-core/](../afsdk-core/README.md) の純粋な Rust 実装を Python の内部拡張モジュール `afsdk_wrapper._rust` として公開する薄いバインディング層。

## 方針

- ドメインロジックを持たず、型変換・エラー変換と `afsdk-core` への委譲のみを行う
- `afsdk_wrapper._rust` は内部モジュールとし、利用者は引き続き `afsdk_wrapper.core` の公開 API を使う
- `order_results` / `order_result_indices` はタグ名の照合・並べ替え・`NOT_FOUND` 生成を `afsdk_core::order_result_indices` に委譲する（FFI をまたぐ `PIValue` の複製を避け、重複要求時のオブジェクト同一性を維持する）
- `pyo3/extension-module` 機能は `pyproject.toml` の `[tool.maturin]` から有効化する（既定では無効にし、リポジトリルートでの `cargo test` / `cargo clippy --all-targets` がリンクエラーなく通るようにする）

## 公開するクラス（列挙型）

`afsdk_core` の列挙型を PyO3 のクラスとして公開し、`afsdk_wrapper.core` から再エクスポートする（`Quality`、`PointType`、`SummaryType`、`PointErrorKind`、`CalculationBasis`、`TimestampCalculation`、`BoundaryType`、`RetrievalMode`、`PageType`）。`src/enums.rs` のマクロで `afsdk_core` の列挙型との相互変換と一緒に定義する。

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

文字列・真偽値・列挙型・整数だけを持つ core のデータ型を PyO3 のクラス（`#[pyclass(frozen, eq, hash, get_all)]`）として公開し、`afsdk_wrapper.core` から再エクスポートする（`StatusFlags`、`DigitalState`、`PointInfo`、`ElementInfo`、`AttributeInfo`、`PointError`、`CursorBoundary`、`ChunkCursorStep`。`src/records.rs`・`src/chunking.rs`）。`StatusFlags`・`PointError`・`CursorBoundary`・`ChunkCursorStep` は `afsdk_core` の同名の型から変換できる。

Python の `@dataclass(frozen=True)` と同じように使える。

- 位置引数・キーワード引数による生成（`DigitalState("No Data", 248)` / `DigitalState(name="No Data", code=248)`）と属性の参照
- `==` / `hash`、不変（属性を変更すると `AttributeError`）、`__module__` は `afsdk_wrapper.core`
- repr は dataclass と同じ形式（`DigitalState(name='No Data', code=248)`。値は Python の `repr` で表す）
- `__match_args__`（`match` 文のクラスパターン）

`dataclasses` との違い（ラッパーの公開 API・テストでは使っていない）:

- 生成時にフィールドの型を検査し、異なる型は `TypeError`（dataclass は検査しない）
- `dataclasses.fields` / `replace` / `asdict` は使えない（`dataclasses.is_dataclass` は偽）

## 公開するクラス（値を含むデータ型）

`PIValue` とそれを含む型（`PointValue`、`PointValues`、`PointSummaries`、`AttributeValue`）を PyO3 のクラスとして公開する（`src/values.rs`）。使い方は上記のデータ型と同じく `@dataclass(frozen=True)` と互換。

- `PIValue` は時刻を UNIX エポックからのマイクロ秒、値を `afsdk_core::PIValueData` と同じ列挙（`float` / `int` / `str` / `bool` / `DigitalState`）で保持する。abi3 では PyO3 の `datetime` の API が使えないため、Python の `datetime` / `timedelta` を呼び出して変換する
  - マイクロ秒から `datetime` を作るときは、`afsdk_core` の `UtcTimestamp::to_civil` で暦の日時に分解し、`datetime(年, 月, 日, 時, 分, 秒, マイクロ秒, timezone.utc)` を 1 回呼び出す（エポックに `timedelta` を足すより Python の呼び出しが少ない）
  - AF SDK の値から作る `PIValue`（`pi_value_from_parts` / `pi_values_from_parts`）は、時刻の `datetime` を最初に `timestamp` を参照したとき（`hash`・repr を含む）に作って保持する。`timestamp` を参照しない処理や `==` の比較で `datetime` を作らないため。範囲は作るときに検査し、2 回目以降の参照は同じオブジェクトを返す
  - `timestamp` はタイムゾーン付きの UTC の `datetime`。オフセットが 0 の別のタイムゾーンは `timezone.utc` にそろえる。タイムゾーンがない、またはオフセットが 0 でなければ `InvalidArgumentError`、`datetime` でなければ `TypeError`
  - `datetime` / `timedelta` からマイクロ秒を求めるときは、エポックとの差を `timedelta(microseconds=1)` で切り捨て除算して 1 回で求める（`days` などの属性を 1 つずつ取り出さない）。タイムゾーンが `timezone.utc` の `datetime` は、オフセットの確認と作り直しを省く。長さ 0 と 1 µs の `timedelta` は最初に作って使い回す
  - 値が上記の型でなければ `TypeError`（`bool` は `int` より先に判定し、型を保つ）
- 値を含む型は、中身（`PIValue`、値のタプル、サマリーの対応表）を Python のオブジェクトへの参照で保持する。取り出すたびに全件を作り直す複製を避け、同一性（`values.values[0] is first`）も保つため。`PointValues` はタプル以外の列も受け付けてタプルにし、要素が `PIValue` でなければ `TypeError`。`PointSummaries` はコンストラクターで受け取った `Mapping`（非 `Mapping` は `TypeError`）を新しい内部 `dict` に写し、読み取り専用ビュー（`MappingProxyType`）として公開する（キーが `SummaryType`・値が `PIValue` のタプルでなければ `TypeError`、変更不能かつ `__hash__` なし）
- `==` / `hash` / repr は、dataclass と同じく Python の規則に従う（`PIValue(t, 1) == PIValue(t, 1.0)` など）。`PIValue` の `==` はマイクロ秒・品質・フラグ・値を Rust 側で直接比較し、`datetime` やタプルを作らない。`PIValue` の値が `NaN` のときは `PIValue` 自身のアドレスに基づく安定した値でハッシュし、`v in {v}` を常に満たす
- `PIValue` の生成（UTC の `datetime` から）は 1 件あたり約 0.34 µs（v0.3.0 は約 0.64 µs、v0.1.0 の Python の dataclass は約 1.3 µs）。値の参照は約 0.03 µs（dataclass は約 0.04 µs）（Linux・Python 3.13 で比べた値）

## 公開するクラス（列指向データ型）

`PointColumns` を PyO3 のクラスとして公開する（`src/columns.rs`）。1 値ごとに `PIValue` オブジェクトを作らず、Rust が所有する連続配列（`Box<[i64]>` / `Box<[f64]>` / `Box<[u8]>`）を Python Buffer Protocol（`__getbuffer__` / `__releasebuffer__`）経由の読み取り専用 1D `memoryview` としてゼロコピーで返す。

- `timestamps_us`（`format="q"`）・`values`（`format="d"`）・`qualities`（`format="B"`）・`flags`（`format="B"`）は、参照のたびに `PyMemoryView_FromObject` で新しい読み取り専用 `memoryview` を返す（配列本体のコピーなし、片方を `release()` しても他に影響しない）
- `len(columns)` は件数、`==` は `point_name` と全列の一致（非数値要素同士は等しく、数値要素同士は `f64` の `==` で比較）、`repr` は `PointColumns(point_name=..., count=...)`
- 定数 `COLUMN_QUALITY_BAD` / `COLUMN_QUALITY_QUESTIONABLE` / `COLUMN_QUALITY_GOOD` / `COLUMN_FLAG_SUBSTITUTED` / `COLUMN_FLAG_ANNOTATED` / `COLUMN_FLAG_NUMERIC` も `afsdk_wrapper.core` から公開する
- サマリーの列指向表現 `PointSummaryColumns(point_name, summaries)` も PyO3 のクラスとして公開する。`summaries` は種別（`SummaryType`）から `PointColumns` への読み取り専用対応表（`MappingProxyType`）で、AF SDK の結果の順を保つ。コンストラクターは受け取った `Mapping`（非 `Mapping` は `TypeError`）を新しい内部 `dict` に写して読み取り専用ビューで包み、キーが `SummaryType`・値が `PointColumns` でなければ `TypeError`、列の `point_name` が異なれば `InvalidArgumentError`。`==` は `point_name` と対応表の一致、`repr` は `PointSummaryColumns(point_name=..., summaries=...)`

## 公開する内部関数（`afsdk_wrapper._rust`）

型定義は [src/afsdk_wrapper/_rust.pyi](../../src/afsdk_wrapper/_rust.pyi) に置く。

| 関数 | 役割 |
| --- | --- |
| `quality_from_status(status: int) -> StatusFlags` | `afsdk_core::quality_from_status` を呼び出し、`StatusFlags` を返す。`CoreError::InvalidArgument` は `ValueError` に変換する |
| `utc_seconds` / `interval_seconds` / `datetime_from_utc_seconds` / `pi_value_from_parts` / `pi_values_from_parts` / `point_values_from_parts` / `point_columns_from_parts` / `point_columns_from_buffers` / `point_columns_batch_from_buffers` | `afsdk_wrapper.core` から公開する変換（仕様は [core の README](../../src/afsdk_wrapper/core/README.md) の「純粋関数」）。時刻の丸め・範囲検査・品質の判定は `afsdk_core` の `UtcTimestamp` / `micros_to_seconds` / `quality_from_status` / `columns` に委譲し、`CoreError::InvalidArgument` は core の `InvalidArgumentError` にする（`src/conversions.rs`・`src/columns.rs`）。`pi_values_from_parts` / `point_values_from_parts` / `point_columns_from_parts` は `list` 入力では中間 `Vec` へのコピーを避けて直接走査し（走査中に要素の変換が Python のコードを呼んでリストの長さが変われば `InvalidArgumentError`）、`point_columns_from_buffers` / `point_columns_batch_from_buffers` は `PyObject_GetBuffer(PyBUF_SIMPLE)` で C 連続バッファをゼロコピー借用する |
| `point_type_from_af_value` / `summary_type_from_af_value` / `summary_types_af_value` / `calculation_basis_af_value` / `timestamp_calculation_af_value` / `boundary_type_af_value` / `retrieval_mode_af_value` / `page_type_af_value` | `afsdk_wrapper.core` から公開する、列挙型と AF SDK の列挙型の値の対応（仕様は [core の README](../../src/afsdk_wrapper/core/README.md) の「純粋関数」）。`afsdk_core` の `af_codes` に委譲し、`CoreError::InvalidArgument` は core の `InvalidArgumentError` にする（`src/conversions.rs`） |
| `point_summaries_from_parts` | `afsdk_core::summary_types_from_af_values` でキーを変換し、値のタプルを 1 回だけ検証して `PointSummaries` を作る（`src/conversions.rs`） |
| `point_summary_columns_from_parts` / `point_summary_columns_from_value_parts` / `concat_point_summary_columns` / `point_summary_columns_batch_from_buffers` | `afsdk_core::columns` に委譲し、種別の値の列と `PointColumns` の列から `PointSummaryColumns` を作る・全種別の値を 1 本にした列（時刻・値・状態）と種別ごとの件数から 1 回で `PointSummaryColumns` を作る（値の取り出しは `point_columns_from_parts` と同じく、3 つの列がリストなら `afsdk_core::plan_summary_value_parts` で検査した後に要素を 1 回だけ走査して中間の `Vec` を作らない。走査中に要素の変換が Python のコードを呼んでリストの長さが変われば `InvalidArgumentError`）・時間窓ごとのチャンクを種別ごとに結合する（チャンクが 1 つならそのまま返す）・サマリーの CSR バッチ（C 連続バッファをゼロコピー借用）を 1 タグ分ずつの `PointSummaryColumns` へデコードする（`src/columns.rs`） |
| `plan_time_windows`（キーワード引数 `min_last_window`）/ `check_interpolated_window` / `check_summary_window` / `advance_chunk_cursor` / `slice_point_columns` / `reverse_point_columns` / `concat_point_columns` | `afsdk_core::chunking`・`afsdk_core::columns` に委譲し、時間窓分割（`min_last_window` 指定時も `plan_time_window_count_with_min_last` の O(1) 算術で窓数だけ求める）・内挿値およびサマリーの時間窓分割条件の検査・カーソル境界重複除去（ネイティブ `int64` バッファはゼロコピー借用、`bytes` / `bytearray` と非 `int64` バッファは `TypeError`）・`PointColumns` の部分スライス・逆順化・連続結合を行う（`src/chunking.rs`・`src/columns.rs`） |
| `check_positive` / `check_monotonic_times` / `parse_element_path` / `parse_attribute_path` / `parse_asset_path` | `afsdk_core::validation` に委譲し、`CoreError::InvalidArgument` は core の `InvalidArgumentError` にする（`check_positive` は `bool` を `TypeError` で拒否。`src/checks.rs`） |
| `order_results(requested: Sequence[str], results: Sequence[T \| PointError]) -> tuple[T \| PointError, ...]` | `afsdk_core::order_result_indices` で照合・並べ替えを行い、元のオブジェクトまたは `PointError`（`kind=NOT_FOUND`）のタプルを返す（単独 `str` / `bytes` / `bytearray` は `TypeError`） |
| `order_result_indices(requested: Sequence[str], result_names: Sequence[str]) -> list[int \| PointError]` | `afsdk_core::order_result_indices` で照合・並べ替えを行い、一致した場合は `result_names` のインデックス（`int`）、存在しない場合は `PointError`（`kind=NOT_FOUND`）を返す |

## ビルド・検証

`pyproject.toml` のビルドバックエンドに `maturin` を使用するため、通常の editable インストールで拡張モジュールがビルドされる。

```bash
python -m pip install -e ".[dev]"
python -m pytest
cargo test
cargo clippy --all-targets -- -D warnings
cargo fmt --check
```
