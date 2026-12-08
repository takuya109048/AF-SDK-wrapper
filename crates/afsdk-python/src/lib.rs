//! `afsdk-core` を Python 内部モジュール `afsdk_wrapper._rust` として公開する薄い PyO3 バインディング。
//!
//! ドメインロジックは持たず、型・エラーの変換と `afsdk-core` への委譲のみを行う。

use afsdk_core::{CoreError, HasPointName, PointError, PointErrorKind, Quality};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

fn quality_as_str(quality: Quality) -> &'static str {
    match quality {
        Quality::Good => "good",
        Quality::Questionable => "questionable",
        Quality::Bad => "bad",
    }
}

fn error_kind_as_str(kind: PointErrorKind) -> &'static str {
    match kind {
        PointErrorKind::NotFound => "not_found",
        PointErrorKind::DataError => "data_error",
    }
}

#[derive(Clone)]
struct IndexedName {
    point_name: String,
    index: usize,
}

impl HasPointName for IndexedName {
    fn point_name(&self) -> &str {
        &self.point_name
    }
}

#[derive(Debug, PartialEq, Eq, IntoPyObject)]
enum OrderPlanEntry {
    Matched(usize),
    Missing((String, &'static str, String)),
}

fn build_order_plan(requested: &[String], result_names: &[String]) -> Vec<OrderPlanEntry> {
    let indexed: Vec<Result<IndexedName, PointError>> = result_names
        .iter()
        .enumerate()
        .map(|(index, name)| {
            Ok(IndexedName {
                point_name: name.clone(),
                index,
            })
        })
        .collect();

    afsdk_core::order_results(requested, &indexed)
        .into_iter()
        .map(|entry| match entry {
            Ok(item) => OrderPlanEntry::Matched(item.index),
            Err(error) => OrderPlanEntry::Missing((
                error.point_name,
                error_kind_as_str(error.kind),
                error.message,
            )),
        })
        .collect()
}

/// `afsdk_core::quality_from_status` の Python 向けラッパー。
#[pyfunction]
fn quality_from_status(status: i64) -> PyResult<(&'static str, bool, bool)> {
    match afsdk_core::quality_from_status(status) {
        Ok(flags) => Ok((
            quality_as_str(flags.quality),
            flags.substituted,
            flags.annotated,
        )),
        Err(CoreError::InvalidArgument(message)) => Err(PyValueError::new_err(message)),
    }
}

/// `afsdk_core::order_results` による照合・並べ替え計画を返す。
#[pyfunction]
fn order_result_indices(requested: Vec<String>, result_names: Vec<String>) -> Vec<OrderPlanEntry> {
    build_order_plan(&requested, &result_names)
}

#[pymodule]
fn _rust(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(quality_from_status, m)?)?;
    m.add_function(wrap_pyfunction!(order_result_indices, m)?)?;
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
                OrderPlanEntry::Missing((
                    "Missing".to_owned(),
                    "not_found",
                    "PI Point not found: Missing".to_owned(),
                )),
                OrderPlanEntry::Matched(0),
            ]
        );
    }

    #[test]
    fn quality_and_error_kind_strings_match_python_enum_values() {
        assert_eq!(quality_as_str(Quality::Good), "good");
        assert_eq!(quality_as_str(Quality::Questionable), "questionable");
        assert_eq!(quality_as_str(Quality::Bad), "bad");
        assert_eq!(error_kind_as_str(PointErrorKind::NotFound), "not_found");
        assert_eq!(error_kind_as_str(PointErrorKind::DataError), "data_error");
    }
}
