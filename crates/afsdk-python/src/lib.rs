//! `afsdk-core` を Python 内部モジュール `afsdk_wrapper._rust` として公開する薄い PyO3 バインディング。
//!
//! ドメインロジックは持たず、型・エラーの変換と `afsdk-core` への委譲のみを行う。

mod checks;
mod chunking;
mod columns;
mod conversions;
mod enums;
mod records;
mod values;

use std::borrow::Cow;

use afsdk_core::CoreError;
use pyo3::exceptions::{PyTypeError, PyValueError};
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::types::{PyByteArray, PyBytes, PyList, PyString, PyTuple};

#[derive(Debug, PartialEq, Eq, IntoPyObject)]
enum OrderPlanEntry {
    Matched(usize),
    Missing(records::PointError),
}

fn build_order_plan<S1: AsRef<str>, S2: AsRef<str>>(
    requested: &[S1],
    result_names: &[S2],
) -> Vec<OrderPlanEntry> {
    afsdk_core::order_result_indices(requested, result_names)
        .into_iter()
        .map(|entry| match entry {
            Ok(index) => OrderPlanEntry::Matched(index),
            Err(error) => OrderPlanEntry::Missing(error.into()),
        })
        .collect()
}

/// Python の文字列列から `Bound<PyString>` のベクタを取り出す（単独の `str` / `bytes` は `TypeError`）。
fn collect_py_strings<'py>(items: &Bound<'py, PyAny>) -> PyResult<Vec<Bound<'py, PyString>>> {
    if items.is_instance_of::<PyString>()
        || items.is_instance_of::<PyBytes>()
        || items.is_instance_of::<PyByteArray>()
    {
        return Err(PyTypeError::new_err(
            "requested must be a sequence of str, not str or bytes",
        ));
    }
    let mut out = if let Ok(list) = items.cast::<PyList>() {
        Vec::with_capacity(list.len())
    } else if let Ok(tuple) = items.cast::<PyTuple>() {
        Vec::with_capacity(tuple.len())
    } else {
        Vec::new()
    };
    for item in items.try_iter()? {
        let obj = item?;
        let text = obj.cast::<PyString>().map_err(|_| {
            PyTypeError::new_err(format!(
                "expected str, got {}",
                obj.get_type()
                    .name()
                    .map_or_else(|_| "unknown".to_owned(), |n| n.to_string())
            ))
        })?;
        out.push(text.clone());
    }
    Ok(out)
}

/// Python の結果列から各要素の `point_name` を保持する中間表現（文字列コピーを避ける）。
enum ExtractedName<'a, 'py> {
    RustStr(&'a str),
    PyStr(Bound<'py, PyString>),
}

fn extract_result_name<'a, 'py>(
    py: Python<'py>,
    item: &'a Bound<'py, PyAny>,
) -> PyResult<ExtractedName<'a, 'py>> {
    if let Ok(values) = item.cast_exact::<values::PointValues>() {
        Ok(ExtractedName::PyStr(
            values.get().point_name_py().bind(py).clone(),
        ))
    } else if let Ok(cols) = item.cast_exact::<columns::PointColumns>() {
        Ok(ExtractedName::PyStr(
            cols.get().point_name_py().bind(py).clone(),
        ))
    } else if let Ok(value) = item.cast_exact::<values::PointValue>() {
        Ok(ExtractedName::PyStr(
            value.get().point_name_py().bind(py).clone(),
        ))
    } else if let Ok(summary_cols) = item.cast_exact::<columns::PointSummaryColumns>() {
        Ok(ExtractedName::PyStr(
            summary_cols.get().point_name_py().bind(py).clone(),
        ))
    } else if let Ok(summaries) = item.cast_exact::<values::PointSummaries>() {
        Ok(ExtractedName::PyStr(
            summaries.get().point_name_py().bind(py).clone(),
        ))
    } else if let Ok(error) = item.cast_exact::<records::PointError>() {
        Ok(ExtractedName::RustStr(error.get().point_name.as_str()))
    } else {
        let attr = item.getattr(intern!(py, "point_name"))?;
        let text = attr
            .cast::<PyString>()
            .map_err(|_| PyTypeError::new_err("point_name must be a str"))?;
        Ok(ExtractedName::PyStr(text.clone()))
    }
}

/// `afsdk_core::quality_from_status` の Python 向けラッパー。
#[pyfunction]
fn quality_from_status(status: i64) -> PyResult<records::StatusFlags> {
    match afsdk_core::quality_from_status(status) {
        Ok(flags) => Ok(flags.into()),
        Err(CoreError::InvalidArgument(message)) => Err(PyValueError::new_err(message)),
    }
}

/// `afsdk_core::order_result_indices` による照合・並べ替え計画を返す。
#[pyfunction]
fn order_result_indices(requested: Vec<String>, result_names: Vec<String>) -> Vec<OrderPlanEntry> {
    build_order_plan(&requested, &result_names)
}

/// 一括取得の結果を、要求したタグ名の順に並べてタプルで返す。
#[pyfunction]
fn order_results<'py>(
    py: Python<'py>,
    requested: &Bound<'py, PyAny>,
    results: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyTuple>> {
    let req_objs = collect_py_strings(requested)?;
    let mut res_objs = if let Ok(list) = results.cast::<PyList>() {
        Vec::with_capacity(list.len())
    } else if let Ok(tuple) = results.cast::<PyTuple>() {
        Vec::with_capacity(tuple.len())
    } else {
        Vec::new()
    };
    for item in results.try_iter()? {
        res_objs.push(item?);
    }

    let req_cows: Vec<Cow<'_, str>> = req_objs
        .iter()
        .map(|text| text.to_cow())
        .collect::<PyResult<_>>()?;
    let res_holders: Vec<ExtractedName<'_, 'py>> = res_objs
        .iter()
        .map(|item| extract_result_name(py, item))
        .collect::<PyResult<_>>()?;
    let res_cows: Vec<Cow<'_, str>> = res_holders
        .iter()
        .map(|holder| match holder {
            ExtractedName::RustStr(text) => Ok(Cow::Borrowed(*text)),
            ExtractedName::PyStr(text) => text.to_cow(),
        })
        .collect::<PyResult<_>>()?;

    let plan = afsdk_core::order_result_indices(&req_cows, &res_cows);
    let mut ordered = Vec::with_capacity(plan.len());
    for entry in plan {
        match entry {
            Ok(index) => ordered.push(res_objs[index].clone()),
            Err(error) => {
                ordered.push(Bound::new(py, records::PointError::from(error))?.into_any())
            }
        }
    }
    PyTuple::new(py, ordered)
}

#[pymodule]
fn _rust(m: &Bound<'_, PyModule>) -> PyResult<()> {
    enums::register(m)?;
    records::register(m)?;
    values::register(m)?;
    columns::register(m)?;
    chunking::register(m)?;
    conversions::register(m)?;
    checks::register(m)?;
    m.add_function(wrap_pyfunction!(quality_from_status, m)?)?;
    m.add_function(wrap_pyfunction!(order_result_indices, m)?)?;
    m.add_function(wrap_pyfunction!(order_results, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn build_order_plan_maps_indices_and_missing_errors() {
        let requested = vec!["b".to_owned(), "Missing".to_owned(), "A".to_owned()];
        let result_names = vec!["a".to_owned(), "B".to_owned()];
        assert_eq!(
            build_order_plan(&requested, &result_names),
            vec![
                OrderPlanEntry::Matched(1),
                OrderPlanEntry::Missing(records::PointError {
                    point_name: "Missing".to_owned(),
                    kind: enums::PointErrorKind::NOT_FOUND,
                    message: "PI Point not found: Missing".to_owned(),
                }),
                OrderPlanEntry::Matched(0),
            ]
        );
    }
}
