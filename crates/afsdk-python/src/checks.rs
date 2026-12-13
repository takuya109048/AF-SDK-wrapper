//! 引数と AF のパスの検査（`afsdk_core::validation` への委譲。`src/afsdk_wrapper/core/README.md`）。

use afsdk_core::{AssetPath, CoreError};
use pyo3::exceptions::PyTypeError;
use pyo3::prelude::*;
use pyo3::types::PyBool;

use crate::values::invalid_argument;

fn core_error(py: Python<'_>, error: CoreError) -> PyErr {
    match error {
        CoreError::InvalidArgument(message) => invalid_argument(py, &message),
    }
}

/// `value` が正の整数か検査する。0 以下は `InvalidArgumentError`（`<name> must be positive`）、`bool` は `TypeError`。
#[pyfunction]
pub fn check_positive(py: Python<'_>, name: &str, value: &Bound<'_, PyAny>) -> PyResult<()> {
    if value.is_instance_of::<PyBool>() {
        return Err(PyTypeError::new_err(format!(
            "{name} must be an int, not bool"
        )));
    }
    let int_value: i64 = value.extract()?;
    afsdk_core::check_positive(name, int_value).map_err(|error| core_error(py, error))
}

/// 時刻の列（UNIX エポックからの秒）が単調（非減少または非増加）か検査する。
///
/// 同じ時刻の連続は許す。有限でない値・増加と減少の混在は `InvalidArgumentError`。
#[pyfunction]
pub fn check_monotonic_times(py: Python<'_>, utc_seconds: Vec<f64>) -> PyResult<()> {
    afsdk_core::check_monotonic_times(&utc_seconds).map_err(|error| core_error(py, error))
}

/// 要素のパス（AF データベースからの相対パス）を検査して返す。
#[pyfunction]
pub fn parse_element_path(py: Python<'_>, path: &str) -> PyResult<String> {
    afsdk_core::element_path(path)
        .map(str::to_owned)
        .map_err(|error| core_error(py, error))
}

/// 属性のパス（`要素|属性`）を検査し、要素のパスと属性のパスに分ける。
#[pyfunction]
pub fn parse_attribute_path(py: Python<'_>, path: &str) -> PyResult<(String, String)> {
    afsdk_core::attribute_path(path)
        .map(|(element, attribute)| (element.to_owned(), attribute.to_owned()))
        .map_err(|error| core_error(py, error))
}

/// `|` を含めば属性のパス、含まなければ要素のパスとして検査し、`(要素のパス, 属性のパス | None)` を返す。
#[pyfunction]
pub fn parse_asset_path(py: Python<'_>, path: &str) -> PyResult<(String, Option<String>)> {
    match afsdk_core::asset_path(path) {
        Ok(AssetPath::Element(element)) => Ok((element.to_owned(), None)),
        Ok(AssetPath::Attribute { element, attribute }) => {
            Ok((element.to_owned(), Some(attribute.to_owned())))
        }
        Err(error) => Err(core_error(py, error)),
    }
}

/// 検査の関数をモジュールに登録する。
pub fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(check_positive, module)?)?;
    module.add_function(wrap_pyfunction!(check_monotonic_times, module)?)?;
    module.add_function(wrap_pyfunction!(parse_element_path, module)?)?;
    module.add_function(wrap_pyfunction!(parse_attribute_path, module)?)?;
    module.add_function(wrap_pyfunction!(parse_asset_path, module)?)?;
    Ok(())
}
