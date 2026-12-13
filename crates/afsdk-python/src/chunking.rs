//! 時間窓分割計画とカーソル境界重複除去の PyO3 バインディング。
//!
//! ドメインロジックは持たず、`afsdk_core::chunking` への委譲と型・エラー変換のみを行う。

use std::ffi::CStr;
use std::mem::align_of;

use afsdk_core::{CoreError, UtcTimestamp};
use pyo3::exceptions::{PyBufferError, PyTypeError};
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::types::{PyList, PyTuple};

use crate::enums::CalculationBasis;
use crate::values::{
    aware_micros, aware_utc_datetime_and_micros, exact_timedelta_and_micros_i128, invalid_argument,
    timedelta_from_micros_i128, timedelta_micros_i128,
};

fn core_error(py: Python<'_>, error: CoreError) -> PyErr {
    match error {
        CoreError::InvalidArgument(message) => invalid_argument(py, &message),
    }
}

/// チャンク・カーソル分割の境界状態（前回チャンク末尾の時刻と出力済み件数）。
#[pyclass(
    frozen,
    eq,
    hash,
    get_all,
    from_py_object,
    module = "afsdk_wrapper.core"
)]
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct CursorBoundary {
    pub timestamp_us: i64,
    pub count_at_timestamp: usize,
}

impl From<afsdk_core::CursorBoundary> for CursorBoundary {
    fn from(boundary: afsdk_core::CursorBoundary) -> Self {
        Self {
            timestamp_us: boundary.timestamp_us,
            count_at_timestamp: boundary.count_at_timestamp,
        }
    }
}

impl From<CursorBoundary> for afsdk_core::CursorBoundary {
    fn from(boundary: CursorBoundary) -> Self {
        Self {
            timestamp_us: boundary.timestamp_us,
            count_at_timestamp: boundary.count_at_timestamp,
        }
    }
}

#[pymethods]
impl CursorBoundary {
    #[new]
    fn py_new(py: Python<'_>, timestamp_us: i64, count_at_timestamp: i128) -> PyResult<Self> {
        if count_at_timestamp <= 0 {
            return Err(invalid_argument(py, "count_at_timestamp must be positive"));
        }
        let count = usize::try_from(count_at_timestamp)
            .map_err(|_| invalid_argument(py, "count_at_timestamp out of range"))?;
        let core = afsdk_core::CursorBoundary::new(timestamp_us, count)
            .map_err(|err| core_error(py, err))?;
        Ok(Self::from(core))
    }

    #[classattr]
    fn __match_args__(py: Python<'_>) -> PyResult<Bound<'_, PyTuple>> {
        PyTuple::new(py, ["timestamp_us", "count_at_timestamp"])
    }

    fn __repr__(&self) -> String {
        format!(
            "CursorBoundary(timestamp_us={}, count_at_timestamp={})",
            self.timestamp_us, self.count_at_timestamp
        )
    }
}

/// 1 チャンク分の境界重複除去および進行判定の結果。
#[pyclass(frozen, eq, hash, get_all, module = "afsdk_wrapper.core")]
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct ChunkCursorStep {
    pub skip_count: usize,
    pub next_boundary: Option<CursorBoundary>,
    pub has_more: bool,
}

impl From<afsdk_core::ChunkCursorStep> for ChunkCursorStep {
    fn from(step: afsdk_core::ChunkCursorStep) -> Self {
        Self {
            skip_count: step.skip_count,
            next_boundary: step.next_boundary.map(CursorBoundary::from),
            has_more: step.has_more,
        }
    }
}

#[pymethods]
impl ChunkCursorStep {
    #[new]
    fn py_new(
        py: Python<'_>,
        skip_count: i64,
        next_boundary: Option<CursorBoundary>,
        has_more: bool,
    ) -> PyResult<Self> {
        let skip = usize::try_from(skip_count)
            .map_err(|_| invalid_argument(py, "skip_count must be non-negative"))?;
        Ok(Self {
            skip_count: skip,
            next_boundary,
            has_more,
        })
    }

    #[classattr]
    fn __match_args__(py: Python<'_>) -> PyResult<Bound<'_, PyTuple>> {
        PyTuple::new(py, ["skip_count", "next_boundary", "has_more"])
    }

    fn __repr__(&self, py: Python<'_>) -> PyResult<String> {
        let boundary_repr = match self.next_boundary {
            Some(boundary) => boundary.__repr__(),
            None => "None".to_owned(),
        };
        let has_more_repr = self.has_more.into_pyobject(py)?.repr()?;
        Ok(format!(
            "ChunkCursorStep(skip_count={}, next_boundary={}, has_more={})",
            self.skip_count, boundary_repr, has_more_repr
        ))
    }
}

/// 2 要素の Python タプル `(first, second)` を `PyTuple_New` で直接作る。
fn make_pair<'py>(
    py: Python<'py>,
    first: &Bound<'py, PyAny>,
    second: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    // SAFETY: GIL 保持下で長さ 2 のタプルを新規確保し、所有参照（`into_ptr`）を 2 要素設定する。
    // `PyTuple_SetItem` は参照を奪い、失敗時はタプル解放時に設定済み要素も適切に解放される。
    unsafe {
        let ptr = ffi::PyTuple_New(2);
        if ptr.is_null() {
            return Err(PyErr::fetch(py));
        }
        let tuple = Bound::from_owned_ptr(py, ptr);
        if ffi::PyTuple_SetItem(tuple.as_ptr(), 0, first.clone().into_ptr()) != 0 {
            return Err(PyErr::fetch(py));
        }
        if ffi::PyTuple_SetItem(tuple.as_ptr(), 1, second.clone().into_ptr()) != 0 {
            return Err(PyErr::fetch(py));
        }
        Ok(tuple)
    }
}

/// 時間範囲 `[start, end]` を幅 `window` の連続した UTC の部分時間範囲に分割する。
///
/// `min_last_window` を指定すると、最後の窓の幅がそれ未満の間は直前の窓に結合する
/// （窓数は `afsdk_core::plan_time_window_count_with_min_last` で O(1) 計算する）。
#[pyfunction]
#[pyo3(signature = (start, end, window, *, min_last_window=None))]
pub fn plan_time_windows<'py>(
    py: Python<'py>,
    start: &Bound<'py, PyAny>,
    end: &Bound<'py, PyAny>,
    window: &Bound<'py, PyAny>,
    min_last_window: Option<&Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyAny>> {
    let (start_dt, start_us) = aware_utc_datetime_and_micros(start)?;
    let (end_dt, end_us) = aware_utc_datetime_and_micros(end)?;
    let (step_td, window_us) = exact_timedelta_and_micros_i128(window)?;
    let count = match min_last_window {
        None => afsdk_core::plan_time_window_count(
            UtcTimestamp::from_micros(start_us),
            UtcTimestamp::from_micros(end_us),
            window_us,
        ),
        Some(min_last) => {
            let min_last_us = timedelta_micros_i128(min_last)?;
            afsdk_core::plan_time_window_count_with_min_last(
                UtcTimestamp::from_micros(start_us),
                UtcTimestamp::from_micros(end_us),
                window_us,
                min_last_us,
            )
        }
    }
    .map_err(|err| core_error(py, err))?;

    let py_count = ffi::Py_ssize_t::try_from(count)
        .map_err(|_| invalid_argument(py, "window count exceeds Py_ssize_t"))?;
    // SAFETY: GIL 保持下で長さ `py_count` の出力タプルを直接確保し、全スロットに 1 回ずつ書き込む。
    let out = unsafe {
        let ptr = ffi::PyTuple_New(py_count);
        if ptr.is_null() {
            return Err(PyErr::fetch(py));
        }
        Bound::from_owned_ptr(py, ptr)
    };

    if count == 1 {
        let pair = if start_us == end_us {
            make_pair(py, &start_dt, &start_dt)?
        } else {
            make_pair(py, &start_dt, &end_dt)?
        };
        // SAFETY: インデックス 0 は `count == 1` の範囲内で、`into_ptr` の所有参照を渡す。
        if unsafe { ffi::PyTuple_SetItem(out.as_ptr(), 0, pair.into_ptr()) } != 0 {
            return Err(PyErr::fetch(py));
        }
        return Ok(out);
    }

    // 隣接窓の境界 datetime は CPython の C 演算（`PyNumber_Add` / `PyNumber_Subtract`）で直接生成し、
    // `w[i][1]` と `w[i + 1][0]` で同一オブジェクトを共有する。
    let descending = start_us > end_us;
    let mut prev_dt = start_dt;
    for idx in 0..(count - 1) {
        let next_dt = if descending {
            prev_dt.sub(&step_td)?
        } else {
            prev_dt.add(&step_td)?
        };
        let pair = make_pair(py, &prev_dt, &next_dt)?;
        let slot = ffi::Py_ssize_t::try_from(idx).expect("bounded by py_count");
        // SAFETY: `slot` は `0..py_count - 1` の範囲内で、各スロットへ 1 回ずつ書き込む。
        if unsafe { ffi::PyTuple_SetItem(out.as_ptr(), slot, pair.into_ptr()) } != 0 {
            return Err(PyErr::fetch(py));
        }
        prev_dt = next_dt;
    }
    let last_pair = make_pair(py, &prev_dt, &end_dt)?;
    // SAFETY: `py_count - 1` は `count >= 2` の最終スロット。
    if unsafe { ffi::PyTuple_SetItem(out.as_ptr(), py_count - 1, last_pair.into_ptr()) } != 0 {
        return Err(PyErr::fetch(py));
    }
    Ok(out)
}

/// 1D C 連続 `int64` バッファの RAII ガード。
struct Int64BufferView {
    view: ffi::Py_buffer,
}

impl Int64BufferView {
    /// `obj` が Buffer Protocol に対応していれば `Some(Ok(view))`、非対応（`TypeError`）なら `None`、
    /// 非連続（`BufferError`）や型不一致は `Some(Err(err))` を返す。
    fn try_acquire(obj: &Bound<'_, PyAny>) -> Option<PyResult<Self>> {
        let py = obj.py();
        let mut view = ffi::Py_buffer::new();
        let flags = ffi::PyBUF_FORMAT | ffi::PyBUF_C_CONTIGUOUS;
        // SAFETY: `obj.as_ptr()` は有効な Python オブジェクト。成功時は `view` が有効になり
        // `Drop` で 1 回だけ解放される。失敗時は Python 例外が設定される。
        let rc = unsafe { ffi::PyObject_GetBuffer(obj.as_ptr(), &raw mut view, flags) };
        if rc != 0 {
            let err = PyErr::fetch(py);
            if err.is_instance_of::<PyTypeError>(py) {
                return None;
            }
            return Some(Err(err));
        }
        let guard = Self { view };
        if guard.view.ndim != 1 {
            return Some(Err(PyTypeError::new_err(format!(
                "timestamps_us buffer must be 1-dimensional, got {} dimensions",
                guard.view.ndim
            ))));
        }
        if !guard.is_native_i64() {
            let fmt = guard.format_str().unwrap_or("<none>");
            return Some(Err(PyTypeError::new_err(format!(
                "timestamps_us buffer must have native int64 format ('q'), got format {fmt:?} (itemsize={})",
                guard.view.itemsize
            ))));
        }
        Some(Ok(guard))
    }

    fn format_str(&self) -> Option<&str> {
        if self.view.format.is_null() {
            return None;
        }
        // SAFETY: `PyBUF_FORMAT` 指定で取得した非 null の format は C 文字列。
        unsafe { CStr::from_ptr(self.view.format).to_str().ok() }
    }

    fn is_native_i64(&self) -> bool {
        if self.view.itemsize != 8 {
            return false;
        }
        let Some(fmt) = self.format_str() else {
            return false;
        };
        #[cfg(target_endian = "little")]
        {
            matches!(fmt, "q" | "@q" | "=q" | "<q" | "l" | "@l" | "=l" | "<l")
        }
        #[cfg(target_endian = "big")]
        {
            matches!(fmt, "q" | "@q" | "=q" | ">q" | "l" | "@l" | "=l" | ">l")
        }
    }

    fn as_i64_slice(&self) -> Option<&[i64]> {
        let byte_len = usize::try_from(self.view.len).ok()?;
        if byte_len == 0 {
            return Some(&[]);
        }
        if self.view.buf.is_null() || !byte_len.is_multiple_of(8) {
            return None;
        }
        let addr = self.view.buf as usize;
        if !addr.is_multiple_of(align_of::<i64>()) {
            return None;
        }
        let count = byte_len / 8;
        // SAFETY: `PyObject_GetBuffer(..., PyBUF_C_CONTIGUOUS)` 成功済み・アライメント確認済み・
        // `itemsize == 8` かつネイティブ `i64` フォーマットを確認済みのため `count` 要素の借用は有効。
        Some(unsafe { std::slice::from_raw_parts(self.view.buf.cast::<i64>(), count) })
    }

    fn to_i64_vec(&self) -> PyResult<Vec<i64>> {
        let byte_len = usize::try_from(self.view.len)
            .map_err(|_| PyBufferError::new_err("negative buffer length"))?;
        if byte_len == 0 {
            return Ok(Vec::new());
        }
        if self.view.buf.is_null() || !byte_len.is_multiple_of(8) {
            return Err(PyBufferError::new_err(
                "timestamps_us buffer byte length must be a multiple of 8",
            ));
        }
        // SAFETY: `PyObject_GetBuffer` 成功済みで `byte_len` バイトの読み取りが有効。
        let bytes = unsafe { std::slice::from_raw_parts(self.view.buf.cast::<u8>(), byte_len) };
        let (chunks, _) = bytes.as_chunks::<8>();
        Ok(chunks.iter().map(|&c| i64::from_ne_bytes(c)).collect())
    }
}

impl Drop for Int64BufferView {
    fn drop(&mut self) {
        // SAFETY: `PyObject_GetBuffer` 成功後の `Py_buffer` を 1 回だけ解放する。
        unsafe { ffi::PyBuffer_Release(&raw mut self.view) };
    }
}

/// チャンクのタイムスタンプ列に対して境界重複スキップ件数・次境界・継続判定を計算する。
#[pyfunction]
#[pyo3(signature = (timestamps_us, previous=None, *, descending=false, max_count=None))]
pub fn advance_chunk_cursor(
    py: Python<'_>,
    timestamps_us: &Bound<'_, PyAny>,
    previous: Option<CursorBoundary>,
    descending: bool,
    max_count: Option<i64>,
) -> PyResult<ChunkCursorStep> {
    let max_count_usize = match max_count {
        None => None,
        Some(raw) if raw <= 0 => {
            return Err(invalid_argument(py, "max_count must be positive"));
        }
        Some(raw) => {
            Some(usize::try_from(raw).map_err(|_| invalid_argument(py, "max_count out of range"))?)
        }
    };
    let prev_core = previous.map(afsdk_core::CursorBoundary::from);

    // `PointColumns.timestamps_us` などの 1D int64 バッファはゼロコピーで直接判定する（O(skip + tail)）。
    // `bytes` / `bytearray` や非 int64 バッファ（`array('i')` 等）もここでフォーマット検査して TypeError にする。
    if !timestamps_us.is_instance_of::<PyList>()
        && !timestamps_us.is_instance_of::<PyTuple>()
        && let Some(buf_res) = Int64BufferView::try_acquire(timestamps_us)
    {
        let buf = buf_res?;
        let step = if let Some(slice) = buf.as_i64_slice() {
            afsdk_core::advance_chunk_cursor(slice, prev_core, descending, max_count_usize)
        } else {
            let owned = buf.to_i64_vec()?;
            afsdk_core::advance_chunk_cursor(&owned, prev_core, descending, max_count_usize)
        }
        .map_err(|err| core_error(py, err))?;
        return Ok(ChunkCursorStep::from(step));
    }

    let owned: Vec<i64> = if let Ok(list) = timestamps_us.cast::<PyList>() {
        let mut out = Vec::with_capacity(list.len());
        for item in list.iter() {
            out.push(item.extract()?);
        }
        out
    } else if let Ok(tuple) = timestamps_us.cast::<PyTuple>() {
        let mut out = Vec::with_capacity(tuple.len());
        for item in tuple.iter() {
            out.push(item.extract()?);
        }
        out
    } else {
        timestamps_us.extract()?
    };

    let step = afsdk_core::advance_chunk_cursor(&owned, prev_core, descending, max_count_usize)
        .map_err(|err| core_error(py, err))?;
    Ok(ChunkCursorStep::from(step))
}

/// 内挿値の時間窓分割の条件を検査する（`afsdk_core::check_interpolated_window`）。
#[pyfunction]
pub fn check_interpolated_window(
    py: Python<'_>,
    start: &Bound<'_, PyAny>,
    end: &Bound<'_, PyAny>,
    interval: &Bound<'_, PyAny>,
    window: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let start_us = aware_micros(start)?;
    let end_us = aware_micros(end)?;
    let interval_us = timedelta_micros_i128(interval)?;
    let window_us = timedelta_micros_i128(window)?;
    afsdk_core::check_interpolated_window(
        UtcTimestamp::from_micros(start_us),
        UtcTimestamp::from_micros(end_us),
        interval_us,
        window_us,
    )
    .map_err(|err| core_error(py, err))
}

/// サマリーの時間窓分割の条件を検査し、最後の窓の最小幅を返す（`afsdk_core::check_summary_window`）。
///
/// イベント重み付けなら `plan_time_windows` の `min_last_window` に渡す `timedelta`、
/// それ以外は `None` を返す。
#[pyfunction]
pub fn check_summary_window<'py>(
    py: Python<'py>,
    start: &Bound<'py, PyAny>,
    end: &Bound<'py, PyAny>,
    duration: &Bound<'py, PyAny>,
    window: &Bound<'py, PyAny>,
    basis: CalculationBasis,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    let start_us = aware_micros(start)?;
    let end_us = aware_micros(end)?;
    let duration_us = timedelta_micros_i128(duration)?;
    let window_us = timedelta_micros_i128(window)?;
    let min_last = afsdk_core::check_summary_window(
        UtcTimestamp::from_micros(start_us),
        UtcTimestamp::from_micros(end_us),
        duration_us,
        window_us,
        afsdk_core::CalculationBasis::from(basis),
    )
    .map_err(|err| core_error(py, err))?;
    min_last
        .map(|micros| timedelta_from_micros_i128(py, micros))
        .transpose()
}

/// チャンク分割の型・関数をモジュールに登録する。
pub fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<CursorBoundary>()?;
    module.add_class::<ChunkCursorStep>()?;
    module.add_function(wrap_pyfunction!(plan_time_windows, module)?)?;
    module.add_function(wrap_pyfunction!(advance_chunk_cursor, module)?)?;
    module.add_function(wrap_pyfunction!(check_interpolated_window, module)?)?;
    module.add_function(wrap_pyfunction!(check_summary_window, module)?)?;
    Ok(())
}
