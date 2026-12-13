//! 列指向データ型 `PointColumns` と変換関数 `point_columns_from_parts` の PyO3 バインディング。
//!
//! Rust が所有する連続配列（`Box<[i64]>` / `Box<[f64]>` / `Box<[u8]>`）を Python Buffer Protocol
//! （`__getbuffer__` / `__releasebuffer__`）経由の読み取り専用 1D `memoryview` としてゼロコピー公開する。

use std::borrow::Cow;

use afsdk_core::{
    COLUMN_FLAG_ANNOTATED, COLUMN_FLAG_NUMERIC, COLUMN_FLAG_SUBSTITUTED, COLUMN_QUALITY_BAD,
    COLUMN_QUALITY_GOOD, COLUMN_QUALITY_QUESTIONABLE, ColumnSlices, CoreError,
    check_summary_column_name, concat_column_slices, decode_le_batch_columns, pack_column_entry,
    plan_summary_columns_concat, plan_summary_entry_groups, plan_summary_value_parts,
    point_columns_from_le_bytes, point_summary_columns_from_value_parts,
    summary_types_from_af_values,
};
use pyo3::exceptions::PyTypeError;
use pyo3::ffi;
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyBytes, PyDict, PyFloat, PyInt, PyList, PyString, PyTuple};

use crate::enums::SummaryType;
use crate::records::DigitalState;
use crate::values::{check_is_mapping, invalid_argument, mapping_proxy};

/// Buffer Protocol 実装用の内部バッファ群。
///
/// PyO3 0.30 の `#[pymethods]` が `__getbuffer__` / `__releasebuffer__` スロット向けに
/// 生成する外部ラッパーコードが Rust 2024 の `unsafe_op_in_unsafe_fn` を踏むため、
/// 許可属性はこのプライベートモジュール内に限定する。
#[allow(unsafe_op_in_unsafe_fn)]
mod buffers {
    use std::ffi::{CStr, c_int};
    use std::mem::size_of;
    use std::ptr;

    use pyo3::exceptions::PyBufferError;
    use pyo3::ffi;
    use pyo3::prelude::*;

    macro_rules! column_buffer {
        ($name:ident, $elem:ty, $fmt:expr) => {
            #[pyclass(frozen, module = "afsdk_wrapper._rust")]
            pub(super) struct $name {
                data: Box<[$elem]>,
                shape: [ffi::Py_ssize_t; 1],
                strides: [ffi::Py_ssize_t; 1],
            }

            impl $name {
                pub(super) fn from_vec(values: Vec<$elem>) -> PyResult<Self> {
                    let len = ffi::Py_ssize_t::try_from(values.len())
                        .map_err(|_| PyBufferError::new_err("buffer length exceeds Py_ssize_t"))?;
                    let itemsize = ffi::Py_ssize_t::try_from(size_of::<$elem>())
                        .map_err(|_| PyBufferError::new_err("itemsize exceeds Py_ssize_t"))?;
                    Ok(Self {
                        data: values.into_boxed_slice(),
                        shape: [len],
                        strides: [itemsize],
                    })
                }

                pub(super) fn as_slice(&self) -> &[$elem] {
                    &self.data
                }
            }

            #[pymethods]
            impl $name {
                unsafe fn __getbuffer__(
                    slf: PyRef<'_, Self>,
                    view: *mut ffi::Py_buffer,
                    flags: c_int,
                ) -> PyResult<()> {
                    if view.is_null() {
                        return Err(PyBufferError::new_err("View is null"));
                    }
                    // PEP 3118: エラー終了時に安全となるよう obj を null で初期化する。
                    unsafe {
                        (*view).obj = ptr::null_mut();
                    }
                    if (flags & ffi::PyBUF_WRITABLE) != 0 {
                        return Err(PyBufferError::new_err("Object is not writable."));
                    }
                    let byte_len = slf
                        .data
                        .len()
                        .checked_mul(size_of::<$elem>())
                        .and_then(|n| ffi::Py_ssize_t::try_from(n).ok())
                        .ok_or_else(|| PyBufferError::new_err("buffer byte length overflow"))?;
                    let fmt: &'static CStr = $fmt;
                    // SAFETY: `view` は非 null を確認済み。`slf` は frozen な PyObject としてヒープに
                    // 固定されており、`Py_INCREF` で `Py_buffer` の生存期間中は解放されない。
                    // `data` は不変の `Box<[$elem]>` で再確保が起きず、空スライスでも非 null かつ
                    // 適切にアラインされたポインタを返すため CPython の memoryview で安全に扱える。
                    unsafe {
                        (*view).obj = slf.as_ptr();
                        ffi::Py_INCREF((*view).obj);
                        (*view).buf = slf.data.as_ptr().cast_mut().cast();
                        (*view).len = byte_len;
                        (*view).readonly = 1;
                        (*view).itemsize = slf.strides[0];
                        (*view).format = if (flags & ffi::PyBUF_FORMAT) != 0 {
                            fmt.as_ptr().cast_mut()
                        } else {
                            ptr::null_mut()
                        };
                        (*view).ndim = 1;
                        (*view).shape = if (flags & ffi::PyBUF_ND) != 0 {
                            slf.shape.as_ptr().cast_mut()
                        } else {
                            ptr::null_mut()
                        };
                        (*view).strides = if (flags & ffi::PyBUF_STRIDES) == ffi::PyBUF_STRIDES {
                            slf.strides.as_ptr().cast_mut()
                        } else {
                            ptr::null_mut()
                        };
                        (*view).suboffsets = ptr::null_mut();
                        (*view).internal = ptr::null_mut();
                    }
                    Ok(())
                }

                unsafe fn __releasebuffer__(&self, _view: *mut ffi::Py_buffer) {}
            }
        };
    }

    column_buffer!(Int64Buffer, i64, c"q");
    column_buffer!(Float64Buffer, f64, c"d");
    column_buffer!(UInt8Buffer, u8, c"B");
}

use buffers::{Float64Buffer, Int64Buffer, UInt8Buffer};

/// Buffer Protocol 実装オブジェクトから読み取り専用 `memoryview` をゼロコピーで作る。
fn memoryview_of<'py>(
    py: Python<'py>,
    owner_ptr: *mut ffi::PyObject,
) -> PyResult<Bound<'py, PyAny>> {
    // SAFETY: `owner_ptr` は有効な Python オブジェクトであり、GIL 保持下で
    // `PyMemoryView_FromObject` が新しい所有参照（またはエラー時 null）を返す。
    unsafe { Bound::from_owned_ptr_or_err(py, ffi::PyMemoryView_FromObject(owner_ptr)) }
}

/// 1 つの PI Point の時系列値を列指向の連続配列（読み取り専用 `memoryview`）で保持する。
#[pyclass(frozen, module = "afsdk_wrapper.core")]
pub struct PointColumns {
    point_name: Py<PyString>,
    timestamps_us: Py<Int64Buffer>,
    values: Py<Float64Buffer>,
    qualities: Py<UInt8Buffer>,
    flags: Py<UInt8Buffer>,
}

impl PointColumns {
    pub(crate) fn point_name_py(&self) -> &Py<PyString> {
        &self.point_name
    }

    fn from_vecs(
        py: Python<'_>,
        point_name: Bound<'_, PyString>,
        timestamps_us: Vec<i64>,
        values: Vec<f64>,
        qualities: Vec<u8>,
        flags: Vec<u8>,
    ) -> PyResult<Self> {
        Ok(Self {
            point_name: point_name.unbind(),
            timestamps_us: Py::new(py, Int64Buffer::from_vec(timestamps_us)?)?,
            values: Py::new(py, Float64Buffer::from_vec(values)?)?,
            qualities: Py::new(py, UInt8Buffer::from_vec(qualities)?)?,
            flags: Py::new(py, UInt8Buffer::from_vec(flags)?)?,
        })
    }
}

#[pymethods]
impl PointColumns {
    #[getter]
    fn point_name<'py>(&self, py: Python<'py>) -> Bound<'py, PyString> {
        self.point_name.bind(py).clone()
    }

    #[getter]
    fn timestamps_us<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        memoryview_of(py, self.timestamps_us.as_ptr())
    }

    #[getter]
    fn values<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        memoryview_of(py, self.values.as_ptr())
    }

    #[getter]
    fn qualities<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        memoryview_of(py, self.qualities.as_ptr())
    }

    #[getter]
    fn flags<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        memoryview_of(py, self.flags.as_ptr())
    }

    fn __len__(&self, py: Python<'_>) -> usize {
        self.timestamps_us.bind(py).get().as_slice().len()
    }

    fn __eq__(&self, other: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        let py = other.py();
        match other.cast::<PointColumns>() {
            Ok(other) => {
                let rhs = other.get();
                let equal = self
                    .point_name
                    .bind(py)
                    .as_any()
                    .eq(rhs.point_name.bind(py))?
                    && self.timestamps_us.bind(py).get().as_slice()
                        == rhs.timestamps_us.bind(py).get().as_slice()
                    && self.qualities.bind(py).get().as_slice()
                        == rhs.qualities.bind(py).get().as_slice()
                    && self.flags.bind(py).get().as_slice() == rhs.flags.bind(py).get().as_slice()
                    && self
                        .values
                        .bind(py)
                        .get()
                        .as_slice()
                        .iter()
                        .zip(rhs.values.bind(py).get().as_slice())
                        .zip(self.flags.bind(py).get().as_slice())
                        .all(|((&a, &b), &flag)| {
                            if (flag & COLUMN_FLAG_NUMERIC) == 0 {
                                true
                            } else {
                                a == b
                            }
                        });
                Ok(equal.into_pyobject(py)?.to_owned().into_any().unbind())
            }
            Err(_) => Ok(py.NotImplemented()),
        }
    }

    fn __repr__(&self, py: Python<'_>) -> PyResult<String> {
        Ok(format!(
            "PointColumns(point_name={}, count={})",
            self.point_name.bind(py).repr()?,
            self.timestamps_us.bind(py).get().as_slice().len()
        ))
    }
}

fn core_error(py: Python<'_>, error: CoreError) -> PyErr {
    match error {
        CoreError::InvalidArgument(message) => invalid_argument(py, &message),
    }
}

/// Python の値から列指向の数値（非数値は `None`）を取り出す。
fn extract_numeric_value(value: &Bound<'_, PyAny>) -> PyResult<Option<f64>> {
    if value.is_exact_instance_of::<PyFloat>() || value.is_exact_instance_of::<PyInt>() {
        Ok(Some(value.extract()?))
    } else if value.is_none() || value.is_exact_instance_of::<PyString>() {
        Ok(None)
    } else if value.is_exact_instance_of::<PyBool>() {
        let flag: bool = value.extract()?;
        Ok(Some(if flag { 1.0 } else { 0.0 }))
    } else if value.cast_exact::<DigitalState>().is_ok() {
        Ok(None)
    } else if value.is_instance_of::<PyBool>() {
        let flag: bool = value.extract()?;
        Ok(Some(if flag { 1.0 } else { 0.0 }))
    } else if value.is_instance_of::<PyInt>() || value.is_instance_of::<PyFloat>() {
        Ok(Some(value.extract()?))
    } else if value.is_instance_of::<PyString>() || value.cast::<DigitalState>().is_ok() {
        Ok(None)
    } else {
        Err(PyTypeError::new_err(format!(
            "value must be float, int, str, bool, DigitalState or None, not {}",
            value.get_type().name()?
        )))
    }
}

/// `PointColumns` の 4 本の列（時刻・値・品質・フラグ）。
type PackedColumns = (Vec<i64>, Vec<f64>, Vec<u8>, Vec<u8>);

/// Python のリストの要素（時刻・値・状態の組）を `count` 件まで 1 回の走査で列に詰める。
///
/// 要素の取り出しが Python のコードを呼んでリストが短くなった場合は、件数の不一致を
/// `InvalidArgumentError` にする（`point_columns_from_parts` と同じ変換規則）。
fn pack_list_entries<'py>(
    py: Python<'py>,
    entries: impl Iterator<Item = ((Bound<'py, PyAny>, Bound<'py, PyAny>), Bound<'py, PyAny>)>,
    count: usize,
) -> PyResult<PackedColumns> {
    let mut timestamps_us = Vec::with_capacity(count);
    let mut out_values = Vec::with_capacity(count);
    let mut qualities = Vec::with_capacity(count);
    let mut flags = Vec::with_capacity(count);
    for ((sec_obj, val_obj), stat_obj) in entries.take(count) {
        let seconds: f64 = sec_obj.extract()?;
        let numeric = extract_numeric_value(&val_obj)?;
        let status: i64 = stat_obj.extract()?;
        let (ts, val, q, f) =
            pack_column_entry(seconds, numeric, status).map_err(|err| core_error(py, err))?;
        timestamps_us.push(ts);
        out_values.push(val);
        qualities.push(q);
        flags.push(f);
    }
    if timestamps_us.len() != count {
        return Err(invalid_argument(
            py,
            "utc_seconds, values and statuses changed during conversion",
        ));
    }
    Ok((timestamps_us, out_values, qualities, flags))
}

/// 時刻（`UtcSeconds`）・値・状態（`AFValueStatus` のビット値）から `PointColumns` を組み立てる。
#[pyfunction]
pub fn point_columns_from_parts<'py>(
    py: Python<'py>,
    point_name: Bound<'py, PyString>,
    utc_seconds: &Bound<'py, PyAny>,
    values: &Bound<'py, PyAny>,
    statuses: &Bound<'py, PyAny>,
) -> PyResult<PointColumns> {
    if let (Ok(sec_list), Ok(val_list), Ok(stat_list)) = (
        utc_seconds.cast::<PyList>(),
        values.cast::<PyList>(),
        statuses.cast::<PyList>(),
    ) {
        let len = sec_list.len();
        if len != val_list.len() || len != stat_list.len() {
            return Err(invalid_argument(
                py,
                "utc_seconds, values and statuses must have the same length",
            ));
        }
        let (timestamps_us, out_values, qualities, flags) = pack_list_entries(
            py,
            sec_list.iter().zip(val_list.iter()).zip(stat_list.iter()),
            len,
        )?;
        if sec_list.len() != len || val_list.len() != len || stat_list.len() != len {
            return Err(invalid_argument(
                py,
                "utc_seconds, values and statuses changed during conversion",
            ));
        }
        return PointColumns::from_vecs(
            py,
            point_name,
            timestamps_us,
            out_values,
            qualities,
            flags,
        );
    }

    let sec_vec: Vec<f64> = utc_seconds.extract()?;
    let val_vec: Vec<Bound<'py, PyAny>> = values.extract()?;
    let stat_vec: Vec<i64> = statuses.extract()?;
    let len = sec_vec.len();
    if len != val_vec.len() || len != stat_vec.len() {
        return Err(invalid_argument(
            py,
            "utc_seconds, values and statuses must have the same length",
        ));
    }
    let mut timestamps_us = Vec::with_capacity(len);
    let mut out_values = Vec::with_capacity(len);
    let mut qualities = Vec::with_capacity(len);
    let mut flags = Vec::with_capacity(len);
    for ((&seconds, val_obj), &status) in sec_vec.iter().zip(&val_vec).zip(&stat_vec) {
        let numeric = extract_numeric_value(val_obj)?;
        let (ts, val, q, f) =
            pack_column_entry(seconds, numeric, status).map_err(|err| core_error(py, err))?;
        timestamps_us.push(ts);
        out_values.push(val);
        qualities.push(q);
        flags.push(f);
    }
    PointColumns::from_vecs(py, point_name, timestamps_us, out_values, qualities, flags)
}

/// Python の C 連続バッファを `PyBUF_SIMPLE` でゼロコピー借用し、ドロップ時に確実に解放する RAII ガード。
struct ContiguousBytesView {
    view: ffi::Py_buffer,
}

impl ContiguousBytesView {
    fn acquire(obj: &Bound<'_, PyAny>) -> PyResult<Self> {
        let mut view = ffi::Py_buffer::new();
        // SAFETY: `obj.as_ptr()` は有効な Python オブジェクト。`PyBUF_SIMPLE` で C 連続の
        // 読み取り専用フラットバイト列を要求し、失敗時（非バッファ・非連続等）は Python 例外が設定される。
        let rc = unsafe { ffi::PyObject_GetBuffer(obj.as_ptr(), &raw mut view, ffi::PyBUF_SIMPLE) };
        if rc != 0 {
            return Err(PyErr::fetch(obj.py()));
        }
        Ok(Self { view })
    }

    fn as_slice(&self) -> &[u8] {
        let len = usize::try_from(self.view.len).unwrap_or(0);
        if len == 0 || self.view.buf.is_null() {
            &[]
        } else {
            // SAFETY: `PyObject_GetBuffer(..., PyBUF_SIMPLE)` 成功済みであり、`self` の生存期間中は
            // バッファがピン留めされているため `len` バイトの読み取りが有効。
            unsafe { std::slice::from_raw_parts(self.view.buf.cast::<u8>(), len) }
        }
    }
}

impl Drop for ContiguousBytesView {
    fn drop(&mut self) {
        // SAFETY: `acquire` 成功後の `Py_buffer` を GIL 保持中に 1 回だけ解放する。
        unsafe { ffi::PyBuffer_Release(&raw mut self.view) };
    }
}

/// C 連続のバイト列／バッファ（リトルエンディアン `i64` / `f64` / `u8` / `u8`）から `PointColumns` を作る。
#[pyfunction]
pub fn point_columns_from_buffers<'py>(
    py: Python<'py>,
    point_name: Bound<'py, PyString>,
    timestamps_us: &Bound<'py, PyAny>,
    values: &Bound<'py, PyAny>,
    qualities: &Bound<'py, PyAny>,
    flags: &Bound<'py, PyAny>,
) -> PyResult<PointColumns> {
    let ts_view = ContiguousBytesView::acquire(timestamps_us)?;
    let val_view = ContiguousBytesView::acquire(values)?;
    let q_view = ContiguousBytesView::acquire(qualities)?;
    let flag_view = ContiguousBytesView::acquire(flags)?;
    let core = point_columns_from_le_bytes(
        "",
        ts_view.as_slice(),
        val_view.as_slice(),
        q_view.as_slice(),
        flag_view.as_slice(),
    )
    .map_err(|err| core_error(py, err))?;
    PointColumns::from_vecs(
        py,
        point_name,
        core.timestamps_us,
        core.values,
        core.qualities,
        core.flags,
    )
}

/// `point_names`（`str` の列。`str` / `bytes` そのものは不可）を `PyString` の列にする。
fn collect_point_names<'py>(
    point_names: &Bound<'py, PyAny>,
) -> PyResult<Vec<Bound<'py, PyString>>> {
    if point_names.is_instance_of::<PyString>() || point_names.is_instance_of::<PyBytes>() {
        return Err(PyTypeError::new_err(
            "point_names must be a sequence of str, not str or bytes",
        ));
    }
    let mut names: Vec<Bound<'py, PyString>> = if let Ok(list) = point_names.cast::<PyList>() {
        Vec::with_capacity(list.len())
    } else if let Ok(tuple) = point_names.cast::<PyTuple>() {
        Vec::with_capacity(tuple.len())
    } else {
        Vec::new()
    };
    for item in point_names.try_iter()? {
        let obj = item?;
        let text = obj.cast::<PyString>().map_err(|_| {
            PyTypeError::new_err(format!(
                "point_names elements must be str, got {}",
                obj.get_type()
                    .name()
                    .map_or_else(|_| "unknown".to_owned(), |n| n.to_string())
            ))
        })?;
        names.push(text.clone());
    }
    Ok(names)
}

/// CSR 形式の複数タグ結合 C 連続バッファから `PointColumns` のタプルを一括構築する。
#[pyfunction]
pub fn point_columns_batch_from_buffers<'py>(
    py: Python<'py>,
    point_names: &Bound<'py, PyAny>,
    offsets: &Bound<'py, PyAny>,
    timestamps_us: &Bound<'py, PyAny>,
    values: &Bound<'py, PyAny>,
    qualities: &Bound<'py, PyAny>,
    flags: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyTuple>> {
    let names = collect_point_names(point_names)?;

    let offsets_view = ContiguousBytesView::acquire(offsets)?;
    let ts_view = ContiguousBytesView::acquire(timestamps_us)?;
    let val_view = ContiguousBytesView::acquire(values)?;
    let q_view = ContiguousBytesView::acquire(qualities)?;
    let flag_view = ContiguousBytesView::acquire(flags)?;

    let decoded = decode_le_batch_columns(
        names.len(),
        offsets_view.as_slice(),
        ts_view.as_slice(),
        val_view.as_slice(),
        q_view.as_slice(),
        flag_view.as_slice(),
    )
    .map_err(|err| core_error(py, err))?;

    let mut items: Vec<Py<PointColumns>> = Vec::with_capacity(decoded.len());
    for (name, col) in names.into_iter().zip(decoded) {
        let pc = PointColumns::from_vecs(
            py,
            name,
            col.timestamps_us,
            col.values,
            col.qualities,
            col.flags,
        )?;
        items.push(Py::new(py, pc)?);
    }
    PyTuple::new(py, items)
}

/// `PointColumns` の `[start, end)` 部分列を再検証なしの連続スライスコピーで作る。
#[pyfunction]
#[pyo3(signature = (columns, start, end=None))]
pub fn slice_point_columns<'py>(
    py: Python<'py>,
    columns: Bound<'py, PointColumns>,
    start: i64,
    end: Option<i64>,
) -> PyResult<Py<PointColumns>> {
    let slf = columns.get();
    let ts = slf.timestamps_us.bind(py).get().as_slice();
    let len = ts.len();
    let start_idx = usize::try_from(start).map_err(|_| {
        invalid_argument(
            py,
            &format!("invalid slice start {start} for PointColumns of length {len}"),
        )
    })?;
    let end_idx = match end {
        None => len,
        Some(raw_end) => usize::try_from(raw_end).map_err(|_| {
            invalid_argument(
                py,
                &format!("invalid slice end {raw_end} for PointColumns of length {len}"),
            )
        })?,
    };
    if start_idx > end_idx || end_idx > len {
        return Err(invalid_argument(
            py,
            &format!(
                "invalid slice range [{start_idx}, {end_idx}) for PointColumns of length {len}"
            ),
        ));
    }
    if start_idx == 0 && end_idx == len {
        return Ok(columns.unbind());
    }
    let vals = slf.values.bind(py).get().as_slice();
    let qs = slf.qualities.bind(py).get().as_slice();
    let fs = slf.flags.bind(py).get().as_slice();
    let sliced = PointColumns::from_vecs(
        py,
        slf.point_name.bind(py).clone(),
        ts[start_idx..end_idx].to_vec(),
        vals[start_idx..end_idx].to_vec(),
        qs[start_idx..end_idx].to_vec(),
        fs[start_idx..end_idx].to_vec(),
    )?;
    Py::new(py, sliced)
}

/// 同一 `point_name` を持つ複数の `PointColumns` を 1 本の連続配列へ結合する。
#[pyfunction]
pub fn concat_point_columns<'py>(
    py: Python<'py>,
    chunks: &Bound<'py, PyAny>,
) -> PyResult<Py<PointColumns>> {
    let mut chunk_objs: Vec<Bound<'py, PointColumns>> = if let Ok(list) = chunks.cast::<PyList>() {
        Vec::with_capacity(list.len())
    } else if let Ok(tuple) = chunks.cast::<PyTuple>() {
        Vec::with_capacity(tuple.len())
    } else {
        Vec::new()
    };
    for item in chunks.try_iter()? {
        let obj = item?;
        let col = obj.cast::<PointColumns>().map_err(|_| {
            PyTypeError::new_err(format!(
                "expected PointColumns, got {}",
                obj.get_type()
                    .name()
                    .map_or_else(|_| "unknown".to_owned(), |n| n.to_string())
            ))
        })?;
        chunk_objs.push(col.clone());
    }
    if chunk_objs.is_empty() {
        return Err(invalid_argument(py, "chunks must not be empty"));
    }
    let first_name = chunk_objs[0].get().point_name.bind(py);
    for col in &chunk_objs[1..] {
        let other_name = col.get().point_name.bind(py);
        if !first_name.as_any().eq(other_name)? {
            return Err(invalid_argument(
                py,
                &format!(
                    "point_name mismatch in concat_point_columns: expected '{}', got '{}'",
                    first_name.to_cow()?,
                    other_name.to_cow()?
                ),
            ));
        }
    }
    if chunk_objs.len() == 1 {
        return Ok(chunk_objs.remove(0).unbind());
    }
    let slices: Vec<ColumnSlices<'_>> = chunk_objs
        .iter()
        .map(|col| {
            let slf = col.get();
            ColumnSlices {
                timestamps_us: slf.timestamps_us.bind(py).get().as_slice(),
                values: slf.values.bind(py).get().as_slice(),
                qualities: slf.qualities.bind(py).get().as_slice(),
                flags: slf.flags.bind(py).get().as_slice(),
            }
        })
        .collect();
    let combined = concat_column_slices("", &slices).map_err(|err| core_error(py, err))?;
    let out = PointColumns::from_vecs(
        py,
        first_name.clone(),
        combined.timestamps_us,
        combined.values,
        combined.qualities,
        combined.flags,
    )?;
    Py::new(py, out)
}

/// `PointColumns` の全列を逆順にした新しい `PointColumns` を返す（0 件・1 件ならそのまま返す）。
#[pyfunction]
pub fn reverse_point_columns<'py>(
    py: Python<'py>,
    columns: Bound<'py, PointColumns>,
) -> PyResult<Py<PointColumns>> {
    let slf = columns.get();
    let ts = slf.timestamps_us.bind(py).get().as_slice();
    if ts.len() <= 1 {
        return Ok(columns.unbind());
    }
    let timestamps_us = ts.iter().rev().copied().collect();
    let values = slf
        .values
        .bind(py)
        .get()
        .as_slice()
        .iter()
        .rev()
        .copied()
        .collect();
    let qualities = slf
        .qualities
        .bind(py)
        .get()
        .as_slice()
        .iter()
        .rev()
        .copied()
        .collect();
    let flags = slf
        .flags
        .bind(py)
        .get()
        .as_slice()
        .iter()
        .rev()
        .copied()
        .collect();
    let reversed = PointColumns::from_vecs(
        py,
        slf.point_name.bind(py).clone(),
        timestamps_us,
        values,
        qualities,
        flags,
    )?;
    Py::new(py, reversed)
}

/// 1 つの PI Point のサマリーを、サマリー種別ごとの `PointColumns` で保持する列指向表現。
///
/// `summaries` は種別をキー、`PointColumns` を値とする読み取り専用ビュー（`MappingProxyType`、AF SDK の結果の順）。
/// 生成時に受け取った対応表を新しい内部 `dict` に写して読み取り専用ビューで包む。
#[pyclass(frozen, module = "afsdk_wrapper.core")]
pub struct PointSummaryColumns {
    point_name: Py<PyString>,
    summaries: Py<PyDict>,
    summaries_view: Py<PyAny>,
}

impl PointSummaryColumns {
    pub(crate) fn point_name_py(&self) -> &Py<PyString> {
        &self.point_name
    }

    fn from_checked_dict(
        py: Python<'_>,
        point_name: Bound<'_, PyString>,
        summaries: Bound<'_, PyDict>,
    ) -> PyResult<Self> {
        let summaries_view = mapping_proxy(py, &summaries)?;
        Ok(Self {
            point_name: point_name.unbind(),
            summaries: summaries.unbind(),
            summaries_view: summaries_view.unbind(),
        })
    }
}

/// 種別ごとの列の `point_name` が結果の `point_name` と一致するか検査する。
fn check_column_name(
    py: Python<'_>,
    point_name: &Bound<'_, PyString>,
    column: &PointColumns,
) -> PyResult<()> {
    let column_name = column.point_name.bind(py);
    if point_name.as_any().eq(column_name)? {
        return Ok(());
    }
    check_summary_column_name(&point_name.to_cow()?, &column_name.to_cow()?)
        .map_err(|err| core_error(py, err))
}

fn validate_summary_column_entry(
    py: Python<'_>,
    point_name: &Bound<'_, PyString>,
    key: &Bound<'_, PyAny>,
    value: &Bound<'_, PyAny>,
) -> PyResult<()> {
    if key.cast::<SummaryType>().is_err() {
        return Err(PyTypeError::new_err("summaries keys must be SummaryType"));
    }
    let column = value
        .cast::<PointColumns>()
        .map_err(|_| PyTypeError::new_err("summaries values must be PointColumns"))?;
    check_column_name(py, point_name, column.get())
}

#[pymethods]
impl PointSummaryColumns {
    #[new]
    fn py_new(point_name: Bound<'_, PyString>, summaries: &Bound<'_, PyAny>) -> PyResult<Self> {
        let py = point_name.py();
        check_is_mapping(summaries)?;
        let copied = PyDict::new(py);
        if let Ok(dict) = summaries.cast::<PyDict>() {
            for (key, value) in dict.iter() {
                validate_summary_column_entry(py, &point_name, &key, &value)?;
                copied.set_item(key, value)?;
            }
        } else {
            for item in summaries.call_method0(intern!(py, "items"))?.try_iter()? {
                let (key, value): (Bound<'_, PyAny>, Bound<'_, PyAny>) = item?.extract()?;
                validate_summary_column_entry(py, &point_name, &key, &value)?;
                copied.set_item(key, value)?;
            }
        }
        Self::from_checked_dict(py, point_name, copied)
    }

    #[getter]
    fn point_name<'py>(&self, py: Python<'py>) -> Bound<'py, PyString> {
        self.point_name.bind(py).clone()
    }

    #[getter]
    fn summaries<'py>(&self, py: Python<'py>) -> Bound<'py, PyAny> {
        self.summaries_view.bind(py).clone()
    }

    #[classattr]
    fn __match_args__(py: Python<'_>) -> PyResult<Bound<'_, PyTuple>> {
        PyTuple::new(py, ["point_name", "summaries"])
    }

    fn __eq__(&self, other: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        let py = other.py();
        match other.cast::<PointSummaryColumns>() {
            Ok(other) => {
                let rhs = other.get();
                let equal = self
                    .point_name
                    .bind(py)
                    .as_any()
                    .eq(rhs.point_name.bind(py))?
                    && self
                        .summaries
                        .bind(py)
                        .as_any()
                        .eq(rhs.summaries.bind(py))?;
                Ok(equal.into_pyobject(py)?.to_owned().into_any().unbind())
            }
            Err(_) => Ok(py.NotImplemented()),
        }
    }

    fn __repr__(&self, py: Python<'_>) -> PyResult<String> {
        Ok(format!(
            "PointSummaryColumns(point_name={}, summaries={})",
            self.point_name.bind(py).repr()?,
            self.summaries.bind(py).repr()?
        ))
    }
}

/// Python の列（`list` / `tuple` / 任意の反復可能）から `PointColumns` を取り出す。
fn collect_point_columns<'py>(
    columns: &Bound<'py, PyAny>,
) -> PyResult<Vec<Bound<'py, PointColumns>>> {
    let mut out = if let Ok(list) = columns.cast::<PyList>() {
        Vec::with_capacity(list.len())
    } else if let Ok(tuple) = columns.cast::<PyTuple>() {
        Vec::with_capacity(tuple.len())
    } else {
        Vec::new()
    };
    for item in columns.try_iter()? {
        let obj = item?;
        let column = obj.cast::<PointColumns>().map_err(|_| {
            PyTypeError::new_err(format!(
                "expected PointColumns, got {}",
                obj.get_type()
                    .name()
                    .map_or_else(|_| "unknown".to_owned(), |n| n.to_string())
            ))
        })?;
        out.push(column.clone());
    }
    Ok(out)
}

/// サマリーの結果のキー（`AFSummaryTypes` の 1 つのフラグの値）と種別ごとの列から
/// `PointSummaryColumns` を作る（`afsdk_core::point_summary_columns_from_parts` と同じ検査）。
#[pyfunction]
pub fn point_summary_columns_from_parts<'py>(
    py: Python<'py>,
    point_name: Bound<'py, PyString>,
    summary_types: Vec<i64>,
    columns: &Bound<'py, PyAny>,
) -> PyResult<Py<PointSummaryColumns>> {
    let columns = collect_point_columns(columns)?;
    if summary_types.len() != columns.len() {
        return Err(invalid_argument(
            py,
            "summary_types and columns must have the same length",
        ));
    }
    let members =
        summary_types_from_af_values(&summary_types).map_err(|err| core_error(py, err))?;
    let summaries = PyDict::new(py);
    for (member, column) in members.into_iter().zip(columns) {
        check_column_name(py, &point_name, column.get())?;
        summaries.set_item(SummaryType::from(member), column)?;
    }
    Py::new(
        py,
        PointSummaryColumns::from_checked_dict(py, point_name, summaries)?,
    )
}

/// 同一 PI Point・同一サマリー種別の集合を持つ複数の `PointSummaryColumns` を、種別ごとに
/// 1 本の連続配列へ結合する（種別の順は先頭チャンクの順。1 件ならそのまま返す）。
#[pyfunction]
pub fn concat_point_summary_columns<'py>(
    py: Python<'py>,
    chunks: &Bound<'py, PyAny>,
) -> PyResult<Py<PointSummaryColumns>> {
    let mut chunk_objs: Vec<Bound<'py, PointSummaryColumns>> =
        if let Ok(list) = chunks.cast::<PyList>() {
            Vec::with_capacity(list.len())
        } else if let Ok(tuple) = chunks.cast::<PyTuple>() {
            Vec::with_capacity(tuple.len())
        } else {
            Vec::new()
        };
    for item in chunks.try_iter()? {
        let obj = item?;
        let chunk = obj.cast::<PointSummaryColumns>().map_err(|_| {
            PyTypeError::new_err(format!(
                "expected PointSummaryColumns, got {}",
                obj.get_type()
                    .name()
                    .map_or_else(|_| "unknown".to_owned(), |n| n.to_string())
            ))
        })?;
        chunk_objs.push(chunk.clone());
    }
    if chunk_objs.len() == 1 {
        return Ok(chunk_objs.remove(0).unbind());
    }

    // 各チャンクの名前・種別・列を取り出す（種別の並びの検査と結合計画は afsdk-core）
    let mut names: Vec<Cow<'_, str>> = Vec::with_capacity(chunk_objs.len());
    let mut type_lists: Vec<Vec<afsdk_core::SummaryType>> = Vec::with_capacity(chunk_objs.len());
    let mut column_lists: Vec<Vec<Bound<'py, PointColumns>>> = Vec::with_capacity(chunk_objs.len());
    for chunk in &chunk_objs {
        let slf = chunk.get();
        let outer_name = slf.point_name.bind(py);
        names.push(outer_name.to_cow()?);
        let dict = slf.summaries.bind(py);
        let mut types = Vec::with_capacity(dict.len());
        let mut cols = Vec::with_capacity(dict.len());
        for (key, value) in dict.iter() {
            types.push(afsdk_core::SummaryType::from(key.extract::<SummaryType>()?));
            let col = value.cast_into::<PointColumns>().map_err(PyErr::from)?;
            check_column_name(py, outer_name, col.get())?;
            cols.push(col);
        }
        type_lists.push(types);
        column_lists.push(cols);
    }
    let (types, positions) = plan_summary_columns_concat(
        names
            .iter()
            .zip(&type_lists)
            .map(|(name, list)| (name.as_ref(), list.as_slice())),
    )
    .map_err(|err| core_error(py, err))?;

    let point_name = chunk_objs[0].get().point_name.bind(py).clone();
    let summaries = PyDict::new(py);
    for (summary_type, slot_positions) in types.into_iter().zip(positions) {
        let slices: Vec<ColumnSlices<'_>> = column_lists
            .iter()
            .zip(&slot_positions)
            .map(|(cols, &index)| {
                let slf = cols[index].get();
                ColumnSlices {
                    timestamps_us: slf.timestamps_us.bind(py).get().as_slice(),
                    values: slf.values.bind(py).get().as_slice(),
                    qualities: slf.qualities.bind(py).get().as_slice(),
                    flags: slf.flags.bind(py).get().as_slice(),
                }
            })
            .collect();
        let combined = concat_column_slices("", &slices).map_err(|err| core_error(py, err))?;
        let column = PointColumns::from_vecs(
            py,
            point_name.clone(),
            combined.timestamps_us,
            combined.values,
            combined.qualities,
            combined.flags,
        )?;
        summaries.set_item(SummaryType::from(summary_type), Py::new(py, column)?)?;
    }
    Py::new(
        py,
        PointSummaryColumns::from_checked_dict(py, point_name, summaries)?,
    )
}

/// サマリーの CSR バッチ（エントリーごとのサマリー種別の値付き）を、1 タグ分ずつの
/// `PointSummaryColumns` のタプルへ一括デコードする（C# ブリッジの `EntryKeys` の受け口）。
#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn point_summary_columns_batch_from_buffers<'py>(
    py: Python<'py>,
    point_names: &Bound<'py, PyAny>,
    summary_types: Vec<i64>,
    offsets: &Bound<'py, PyAny>,
    timestamps_us: &Bound<'py, PyAny>,
    values: &Bound<'py, PyAny>,
    qualities: &Bound<'py, PyAny>,
    flags: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyTuple>> {
    let names = collect_point_names(point_names)?;
    let texts = names
        .iter()
        .map(|name| name.to_cow())
        .collect::<PyResult<Vec<_>>>()?;
    let groups =
        plan_summary_entry_groups(&texts, &summary_types).map_err(|err| core_error(py, err))?;

    let offsets_view = ContiguousBytesView::acquire(offsets)?;
    let ts_view = ContiguousBytesView::acquire(timestamps_us)?;
    let val_view = ContiguousBytesView::acquire(values)?;
    let q_view = ContiguousBytesView::acquire(qualities)?;
    let flag_view = ContiguousBytesView::acquire(flags)?;
    let mut decoded = decode_le_batch_columns(
        names.len(),
        offsets_view.as_slice(),
        ts_view.as_slice(),
        val_view.as_slice(),
        q_view.as_slice(),
        flag_view.as_slice(),
    )
    .map_err(|err| core_error(py, err))?
    .into_iter();

    let mut items: Vec<Py<PointSummaryColumns>> = Vec::with_capacity(groups.len());
    for group in groups {
        let point_name = &names[group.start];
        let summaries = PyDict::new(py);
        for (member, col) in group.summary_types.into_iter().zip(decoded.by_ref()) {
            let column = PointColumns::from_vecs(
                py,
                point_name.clone(),
                col.timestamps_us,
                col.values,
                col.qualities,
                col.flags,
            )?;
            summaries.set_item(SummaryType::from(member), Py::new(py, column)?)?;
        }
        items.push(Py::new(
            py,
            PointSummaryColumns::from_checked_dict(py, point_name.clone(), summaries)?,
        )?);
    }
    PyTuple::new(py, items)
}

/// サマリーの 1 タグ分の結果を、種別ごとの件数で区切った平らな列から `PointSummaryColumns` にする。
///
/// 3 つの列がリストなら、検査（[`plan_summary_value_parts`]）の後に要素を 1 回だけ走査して
/// 種別ごとの列に詰める（中間の `Vec` を作らない）。それ以外の列は取り出してから変換する。
#[pyfunction(name = "point_summary_columns_from_value_parts")]
pub fn py_point_summary_columns_from_value_parts<'py>(
    py: Python<'py>,
    point_name: Bound<'py, PyString>,
    summary_types: Vec<i64>,
    counts: Vec<i128>,
    utc_seconds: &Bound<'py, PyAny>,
    values: &Bound<'py, PyAny>,
    statuses: &Bound<'py, PyAny>,
) -> PyResult<PointSummaryColumns> {
    let counts: Vec<usize> = counts
        .into_iter()
        .map(|raw| {
            if raw < 0 {
                return Err(invalid_argument(py, "counts must be non-negative"));
            }
            usize::try_from(raw).map_err(|_| invalid_argument(py, "counts overflow"))
        })
        .collect::<PyResult<_>>()?;

    if let (Ok(sec_list), Ok(val_list), Ok(stat_list)) = (
        utc_seconds.cast::<PyList>(),
        values.cast::<PyList>(),
        statuses.cast::<PyList>(),
    ) {
        let total_len = sec_list.len();
        let plan = plan_summary_value_parts(
            &summary_types,
            &counts,
            total_len,
            val_list.len(),
            stat_list.len(),
        )
        .map_err(|err| core_error(py, err))?;
        let mut entries = sec_list.iter().zip(val_list.iter()).zip(stat_list.iter());
        let summaries = PyDict::new(py);
        for (member, count) in plan {
            let (timestamps_us, out_values, qualities, flags) =
                pack_list_entries(py, entries.by_ref(), count)?;
            let column = PointColumns::from_vecs(
                py,
                point_name.clone(),
                timestamps_us,
                out_values,
                qualities,
                flags,
            )?;
            summaries.set_item(SummaryType::from(member), Py::new(py, column)?)?;
        }
        if sec_list.len() != total_len
            || val_list.len() != total_len
            || stat_list.len() != total_len
        {
            return Err(invalid_argument(
                py,
                "utc_seconds, values and statuses changed during conversion",
            ));
        }
        return PointSummaryColumns::from_checked_dict(py, point_name, summaries);
    }

    let utc_seconds: Vec<f64> = utc_seconds.extract()?;
    let values: Vec<Bound<'py, PyAny>> = values.extract()?;
    let statuses: Vec<i64> = statuses.extract()?;
    let numeric = values
        .iter()
        .map(extract_numeric_value)
        .collect::<PyResult<Vec<_>>>()?;
    let result = point_summary_columns_from_value_parts(
        "",
        &summary_types,
        &counts,
        &utc_seconds,
        &numeric,
        &statuses,
    )
    .map_err(|err| core_error(py, err))?;
    let summaries = PyDict::new(py);
    for (member, column) in result.summaries {
        let column = PointColumns::from_vecs(
            py,
            point_name.clone(),
            column.timestamps_us,
            column.values,
            column.qualities,
            column.flags,
        )?;
        summaries.set_item(SummaryType::from(member), Py::new(py, column)?)?;
    }
    PointSummaryColumns::from_checked_dict(py, point_name, summaries)
}

/// 列指向の型・定数・関数をモジュールに登録する。
pub fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<PointColumns>()?;
    module.add_class::<PointSummaryColumns>()?;
    module.add("COLUMN_QUALITY_BAD", COLUMN_QUALITY_BAD)?;
    module.add("COLUMN_QUALITY_QUESTIONABLE", COLUMN_QUALITY_QUESTIONABLE)?;
    module.add("COLUMN_QUALITY_GOOD", COLUMN_QUALITY_GOOD)?;
    module.add("COLUMN_FLAG_SUBSTITUTED", COLUMN_FLAG_SUBSTITUTED)?;
    module.add("COLUMN_FLAG_ANNOTATED", COLUMN_FLAG_ANNOTATED)?;
    module.add("COLUMN_FLAG_NUMERIC", COLUMN_FLAG_NUMERIC)?;
    module.add_function(wrap_pyfunction!(point_columns_from_parts, module)?)?;
    module.add_function(wrap_pyfunction!(point_columns_from_buffers, module)?)?;
    module.add_function(wrap_pyfunction!(point_columns_batch_from_buffers, module)?)?;
    module.add_function(wrap_pyfunction!(slice_point_columns, module)?)?;
    module.add_function(wrap_pyfunction!(reverse_point_columns, module)?)?;
    module.add_function(wrap_pyfunction!(concat_point_columns, module)?)?;
    module.add_function(wrap_pyfunction!(point_summary_columns_from_parts, module)?)?;
    module.add_function(wrap_pyfunction!(concat_point_summary_columns, module)?)?;
    module.add_function(wrap_pyfunction!(
        point_summary_columns_batch_from_buffers,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(
        py_point_summary_columns_from_value_parts,
        module
    )?)?;
    Ok(())
}
