//! AF SDK の値・規則に関わる、.NET に触れない処理（`afsdk_core::af` の Python 向けラッパー）。

use afsdk_core::CoreError;
use pyo3::exceptions::PyTypeError;
use pyo3::prelude::*;

use crate::enums::{
    BoundaryType, CalculationBasis, PointType, RetrievalMode, SummaryType, TimestampCalculation,
};
use crate::values::invalid_argument;

fn core_error(py: Python<'_>, error: CoreError) -> PyErr {
    match error {
        CoreError::InvalidArgument(message) => invalid_argument(py, &message),
    }
}

/// `PIPointType` の数値から `PointType` を求める。
#[pyfunction]
pub fn point_type_from_af_code(py: Python<'_>, code: i64) -> PyResult<PointType> {
    afsdk_core::PointType::from_af_code(code)
        .map(PointType::from)
        .map_err(|error| core_error(py, error))
}

/// サマリー種別の集合を `AFSummaryTypes` のフラグ（ビット和）にする。空なら `InvalidArgumentError`。
#[pyfunction]
pub fn summary_types_af_flags(py: Python<'_>, types: &Bound<'_, PyAny>) -> PyResult<i64> {
    let members = types
        .try_iter()?
        .map(|item| {
            Ok(afsdk_core::SummaryType::from(
                item?.extract::<SummaryType>()?,
            ))
        })
        .collect::<PyResult<Vec<_>>>()?;
    afsdk_core::summary_types_af_flags(&members).map_err(|error| core_error(py, error))
}

/// `AFSummaryTypes` の 1 つのフラグの値から `SummaryType` を求める。
#[pyfunction]
pub fn summary_type_from_af_flag(py: Python<'_>, flag: i64) -> PyResult<SummaryType> {
    afsdk_core::SummaryType::from_af_flag(flag)
        .map(SummaryType::from)
        .map_err(|error| core_error(py, error))
}

/// `CalculationBasis` / `TimestampCalculation` / `BoundaryType` / `RetrievalMode` に対応する AF SDK の列挙型の数値。
#[pyfunction]
pub fn af_code(member: &Bound<'_, PyAny>) -> PyResult<i64> {
    if let Ok(basis) = member.extract::<CalculationBasis>() {
        Ok(afsdk_core::CalculationBasis::from(basis).af_code())
    } else if let Ok(timestamp) = member.extract::<TimestampCalculation>() {
        Ok(afsdk_core::TimestampCalculation::from(timestamp).af_code())
    } else if let Ok(boundary) = member.extract::<BoundaryType>() {
        Ok(afsdk_core::BoundaryType::from(boundary).af_code())
    } else if let Ok(mode) = member.extract::<RetrievalMode>() {
        Ok(afsdk_core::RetrievalMode::from(mode).af_code())
    } else {
        Err(PyTypeError::new_err(format!(
            "af_code() does not support {}",
            member.get_type().name()?
        )))
    }
}

/// AF データベースからの要素の相対パス（`Area1\Pump01`）を検査する。
#[pyfunction]
pub fn check_element_path(py: Python<'_>, path: &str) -> PyResult<()> {
    afsdk_core::check_element_path(path).map_err(|error| core_error(py, error))
}

/// 属性の相対パス（`Area1\Pump01|Flow`）を、要素のパスと属性のパスに分けて検査する。
#[pyfunction]
pub fn split_attribute_path(py: Python<'_>, path: &str) -> PyResult<(String, String)> {
    afsdk_core::split_attribute_path(path)
        .map(|(element, attribute)| (element.to_owned(), attribute.to_owned()))
        .map_err(|error| core_error(py, error))
}

/// 正の値であることを検査する（`count`・`page_size` など）。
#[pyfunction]
pub fn check_positive(py: Python<'_>, name: &str, value: i64) -> PyResult<()> {
    afsdk_core::check_positive(name, value).map_err(|error| core_error(py, error))
}

/// 関数をモジュールに登録する。
pub fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(point_type_from_af_code, module)?)?;
    module.add_function(wrap_pyfunction!(summary_types_af_flags, module)?)?;
    module.add_function(wrap_pyfunction!(summary_type_from_af_flag, module)?)?;
    module.add_function(wrap_pyfunction!(af_code, module)?)?;
    module.add_function(wrap_pyfunction!(check_element_path, module)?)?;
    module.add_function(wrap_pyfunction!(split_attribute_path, module)?)?;
    module.add_function(wrap_pyfunction!(check_positive, module)?)?;
    Ok(())
}
