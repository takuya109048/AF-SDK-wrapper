//! AF SDK の値と core のデータ型の間の、.NET に触れない変換（`src/afsdk_wrapper/core/README.md`）。
//!
//! adapters は .NET のオブジェクトから数値・文字列などを取り出して渡し、時刻の丸め・品質の判定・
//! `PIValue` の組み立ては `afsdk_core` の実装で行う。

use afsdk_core::{CoreError, UtcTimestamp, quality_from_status};
use pyo3::exceptions::{PyOverflowError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::PyTuple;

use crate::values::{
    PIValue, PIValueData, aware_micros, invalid_argument, timedelta_micros, utc_datetime,
};

fn core_error(py: Python<'_>, error: CoreError) -> PyErr {
    match error {
        CoreError::InvalidArgument(message) => invalid_argument(py, &message),
    }
}

/// Python の `datetime` の範囲を超える時刻（`OverflowError` / `ValueError`）を `InvalidArgumentError` にする。
fn datetime_range_error(py: Python<'_>, error: PyErr) -> PyErr {
    if error.is_instance_of::<PyOverflowError>(py) || error.is_instance_of::<PyValueError>(py) {
        invalid_argument(py, &format!("time out of range: {error}"))
    } else {
        error
    }
}

/// タイムゾーン付きの `datetime` を UNIX エポックからの秒（`AFTime(Double)` に渡す値）にする。
#[pyfunction]
pub fn utc_seconds(time: &Bound<'_, PyAny>) -> PyResult<f64> {
    Ok(UtcTimestamp::from_micros(aware_micros(time)?).as_seconds())
}

/// `timedelta` を秒（`AFTimeSpan` の秒の引数に渡す値）にする。
#[pyfunction]
pub fn interval_seconds(interval: &Bound<'_, PyAny>) -> PyResult<f64> {
    Ok(UtcTimestamp::from_micros(timedelta_micros(interval)?).as_seconds())
}

/// UNIX エポックからの秒（`AFTime.UtcSeconds`）を、マイクロ秒に丸めた UTC の `datetime` にする。
#[pyfunction]
pub fn datetime_from_utc_seconds(py: Python<'_>, seconds: f64) -> PyResult<Bound<'_, PyAny>> {
    let timestamp = UtcTimestamp::from_seconds(seconds).map_err(|error| core_error(py, error))?;
    utc_datetime(py, timestamp.as_micros()).map_err(|error| datetime_range_error(py, error))
}

fn build_pi_value(
    py: Python<'_>,
    seconds: f64,
    value: &Bound<'_, PyAny>,
    status: i64,
) -> PyResult<PIValue> {
    let timestamp = UtcTimestamp::from_seconds(seconds).map_err(|error| core_error(py, error))?;
    let flags = quality_from_status(status).map_err(|error| core_error(py, error))?;
    PIValue::from_parts(
        py,
        timestamp.as_micros(),
        PIValueData::extract(value)?,
        flags,
    )
    .map_err(|error| datetime_range_error(py, error))
}

/// AF SDK の値から取り出した時刻（`UtcSeconds`）・値・状態（`AFValueStatus` のビット値）で `PIValue` を作る。
#[pyfunction]
pub fn pi_value_from_parts(
    py: Python<'_>,
    utc_seconds: f64,
    value: &Bound<'_, PyAny>,
    status: i64,
) -> PyResult<PIValue> {
    build_pi_value(py, utc_seconds, value, status)
}

/// `pi_value_from_parts` を列でまとめて行い、`PIValue` のタプルを返す（呼び出しの回数を減らすため）。
#[pyfunction]
pub fn pi_values_from_parts<'py>(
    py: Python<'py>,
    utc_seconds: Vec<f64>,
    values: Vec<Bound<'py, PyAny>>,
    statuses: Vec<i64>,
) -> PyResult<Bound<'py, PyTuple>> {
    if utc_seconds.len() != values.len() || values.len() != statuses.len() {
        return Err(invalid_argument(
            py,
            "utc_seconds, values and statuses must have the same length",
        ));
    }
    let built = utc_seconds
        .iter()
        .zip(&values)
        .zip(&statuses)
        .map(|((&seconds, value), &status)| {
            Bound::new(py, build_pi_value(py, seconds, value, status)?)
        })
        .collect::<PyResult<Vec<_>>>()?;
    PyTuple::new(py, built)
}

/// 変換の関数をモジュールに登録する。
pub fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(utc_seconds, module)?)?;
    module.add_function(wrap_pyfunction!(interval_seconds, module)?)?;
    module.add_function(wrap_pyfunction!(datetime_from_utc_seconds, module)?)?;
    module.add_function(wrap_pyfunction!(pi_value_from_parts, module)?)?;
    module.add_function(wrap_pyfunction!(pi_values_from_parts, module)?)?;
    Ok(())
}
