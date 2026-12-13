//! AF SDK の値と core のデータ型の間の、.NET に触れない変換（`src/afsdk_wrapper/core/README.md`）。
//!
//! adapters は .NET のオブジェクトから数値・文字列などを取り出して渡し、時刻の丸め・品質の判定・
//! `PIValue` の組み立て、列挙型と AF SDK の列挙型の値の対応は `afsdk_core` の実装で行う。

use afsdk_core::{CoreError, UtcTimestamp, micros_to_seconds, quality_from_status};
use pyo3::exceptions::{PyOverflowError, PyTypeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList, PyString, PyTuple};

use crate::enums::{
    BoundaryType, CalculationBasis, PageType, PointType, RetrievalMode, SummaryType,
    TimestampCalculation,
};
use crate::values::{
    PIValue, PIValueData, PointSummaries, PointValues, aware_micros, invalid_argument,
    pi_value_tuple, timedelta_micros_i128, utc_datetime,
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
    Ok(micros_to_seconds(timedelta_micros_i128(interval)?))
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
    PIValue::from_parts(timestamp.as_micros(), PIValueData::extract(value)?, flags)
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

fn build_pi_values_tuple<'py>(
    py: Python<'py>,
    utc_seconds: &Bound<'py, PyAny>,
    values: &Bound<'py, PyAny>,
    statuses: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyTuple>> {
    // 呼び出し元の大多数（list の 3 つ組）は中間 Vec へのコピーを省いて直接走査する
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
        let mut built = Vec::with_capacity(len);
        for ((sec_obj, val_obj), stat_obj) in
            sec_list.iter().zip(val_list.iter()).zip(stat_list.iter())
        {
            let seconds: f64 = sec_obj.extract()?;
            let status: i64 = stat_obj.extract()?;
            built.push(Bound::new(
                py,
                build_pi_value(py, seconds, &val_obj, status)?,
            )?);
        }
        if built.len() != len
            || sec_list.len() != len
            || val_list.len() != len
            || stat_list.len() != len
        {
            return Err(invalid_argument(
                py,
                "utc_seconds, values and statuses changed during conversion",
            ));
        }
        return PyTuple::new(py, built);
    }

    let sec_vec: Vec<f64> = utc_seconds.extract()?;
    let val_vec: Vec<Bound<'py, PyAny>> = values.extract()?;
    let stat_vec: Vec<i64> = statuses.extract()?;
    if sec_vec.len() != val_vec.len() || val_vec.len() != stat_vec.len() {
        return Err(invalid_argument(
            py,
            "utc_seconds, values and statuses must have the same length",
        ));
    }
    let mut built = Vec::with_capacity(sec_vec.len());
    for ((&seconds, value), &status) in sec_vec.iter().zip(&val_vec).zip(&stat_vec) {
        built.push(Bound::new(py, build_pi_value(py, seconds, value, status)?)?);
    }
    PyTuple::new(py, built)
}

/// `pi_value_from_parts` を列でまとめて行い、`PIValue` のタプルを返す（呼び出しの回数を減らすため）。
#[pyfunction]
pub fn pi_values_from_parts<'py>(
    py: Python<'py>,
    utc_seconds: &Bound<'py, PyAny>,
    values: &Bound<'py, PyAny>,
    statuses: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyTuple>> {
    build_pi_values_tuple(py, utc_seconds, values, statuses)
}

/// `pi_values_from_parts` と同じ変換を行い、生成済みのタプルの再検証を省いて `PointValues` を作る。
#[pyfunction]
pub fn point_values_from_parts<'py>(
    py: Python<'py>,
    point_name: Bound<'py, PyString>,
    utc_seconds: &Bound<'py, PyAny>,
    values: &Bound<'py, PyAny>,
    statuses: &Bound<'py, PyAny>,
) -> PyResult<PointValues> {
    let built = build_pi_values_tuple(py, utc_seconds, values, statuses)?;
    Ok(PointValues::from_checked_tuple(point_name, built))
}

/// AF SDK の `PIPointType` の値を `PointType` にする。対応しない値は `InvalidArgumentError`。
#[pyfunction]
pub fn point_type_from_af_value(py: Python<'_>, value: i64) -> PyResult<PointType> {
    afsdk_core::PointType::from_af_value(value)
        .map(PointType::from)
        .map_err(|error| core_error(py, error))
}

/// AF SDK の `AFSummaryTypes` の 1 つのフラグの値を `SummaryType` にする。対応しない値は `InvalidArgumentError`。
#[pyfunction]
pub fn summary_type_from_af_value(py: Python<'_>, value: i64) -> PyResult<SummaryType> {
    afsdk_core::SummaryType::from_af_value(value)
        .map(SummaryType::from)
        .map_err(|error| core_error(py, error))
}

/// `SummaryType` の集合を `AFSummaryTypes` のフラグの値に合成する。空なら `InvalidArgumentError`。
#[pyfunction]
pub fn summary_types_af_value(py: Python<'_>, types: &Bound<'_, PyAny>) -> PyResult<i64> {
    let members = types
        .try_iter()?
        .map(|item| {
            Ok(afsdk_core::SummaryType::from(
                item?.extract::<SummaryType>()?,
            ))
        })
        .collect::<PyResult<Vec<_>>>()?;
    afsdk_core::summary_types_af_value(members).map_err(|error| core_error(py, error))
}

/// サマリーの結果（種別の値 `AFSummaryTypes` と値の列の組）から `PointSummaries` を作る。
///
/// 種別の値に対応しないもの・重複がある、または 2 つの列の長さが異なれば `InvalidArgumentError`。
#[pyfunction]
pub fn point_summaries_from_parts<'py>(
    py: Python<'py>,
    point_name: Bound<'py, PyString>,
    summary_types: Vec<i64>,
    values: Vec<Bound<'py, PyAny>>,
) -> PyResult<PointSummaries> {
    if summary_types.len() != values.len() {
        return Err(invalid_argument(
            py,
            "summary_types and values must have the same length",
        ));
    }
    let members = afsdk_core::summary_types_from_af_values(&summary_types)
        .map_err(|error| core_error(py, error))?;
    let summaries = PyDict::new(py);
    for (member, group) in members.into_iter().zip(values) {
        if group.cast::<PyTuple>().is_err() {
            return Err(PyTypeError::new_err(
                "summaries values must be tuples of PIValue",
            ));
        }
        let checked = pi_value_tuple(&group)?;
        summaries.set_item(SummaryType::from(member), checked)?;
    }
    PointSummaries::from_checked_dict(py, point_name, summaries)
}

/// `CalculationBasis` を AF SDK の `AFCalculationBasis` の値にする。
#[pyfunction]
pub fn calculation_basis_af_value(basis: CalculationBasis) -> i64 {
    afsdk_core::CalculationBasis::from(basis).af_value()
}

/// `TimestampCalculation` を AF SDK の `AFTimestampCalculation` の値にする。
#[pyfunction]
pub fn timestamp_calculation_af_value(timestamp: TimestampCalculation) -> i64 {
    afsdk_core::TimestampCalculation::from(timestamp).af_value()
}

/// `BoundaryType` を AF SDK の `AFBoundaryType` の値にする。
#[pyfunction]
pub fn boundary_type_af_value(boundary: BoundaryType) -> i64 {
    afsdk_core::BoundaryType::from(boundary).af_value()
}

/// `RetrievalMode` を AF SDK の `AFRetrievalMode` の値にする。
#[pyfunction]
pub fn retrieval_mode_af_value(mode: RetrievalMode) -> i64 {
    afsdk_core::RetrievalMode::from(mode).af_value()
}

/// `PageType` を AF SDK の `PIPageType` の値にする。
#[pyfunction]
pub fn page_type_af_value(page_type: PageType) -> i64 {
    afsdk_core::PageType::from(page_type).af_value()
}

/// 変換の関数をモジュールに登録する。
pub fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(utc_seconds, module)?)?;
    module.add_function(wrap_pyfunction!(interval_seconds, module)?)?;
    module.add_function(wrap_pyfunction!(datetime_from_utc_seconds, module)?)?;
    module.add_function(wrap_pyfunction!(pi_value_from_parts, module)?)?;
    module.add_function(wrap_pyfunction!(pi_values_from_parts, module)?)?;
    module.add_function(wrap_pyfunction!(point_values_from_parts, module)?)?;
    module.add_function(wrap_pyfunction!(point_summaries_from_parts, module)?)?;
    module.add_function(wrap_pyfunction!(point_type_from_af_value, module)?)?;
    module.add_function(wrap_pyfunction!(summary_type_from_af_value, module)?)?;
    module.add_function(wrap_pyfunction!(summary_types_af_value, module)?)?;
    module.add_function(wrap_pyfunction!(calculation_basis_af_value, module)?)?;
    module.add_function(wrap_pyfunction!(timestamp_calculation_af_value, module)?)?;
    module.add_function(wrap_pyfunction!(boundary_type_af_value, module)?)?;
    module.add_function(wrap_pyfunction!(retrieval_mode_af_value, module)?)?;
    module.add_function(wrap_pyfunction!(page_type_af_value, module)?)?;
    Ok(())
}
