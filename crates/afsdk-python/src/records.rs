//! 文字列・真偽値・列挙型だけを持つ core のデータ型を Python に公開する PyO3 クラス。
//!
//! Python の `@dataclass(frozen=True)` と互換の使い方ができるようにする（`crates/afsdk-python/README.md`）。
//! - 位置引数・キーワード引数による生成、属性の参照、`==` / `hash`、不変
//! - `DigitalState(name='No Data', code=248)` 形式の repr（値は Python の `repr` で表す）
//! - `__match_args__`（`match` 文のクラスパターン）

use pyo3::prelude::*;
use pyo3::types::PyTuple;

use crate::enums::{PointErrorKind, PointType, Quality};

/// `Name(field=repr(value), ...)` 形式の repr を作る。
fn dataclass_repr(name: &str, fields: &[(&str, Bound<'_, PyAny>)]) -> PyResult<String> {
    let parts = fields
        .iter()
        .map(|(field, value)| Ok(format!("{field}={}", value.repr()?)))
        .collect::<PyResult<Vec<_>>>()?;
    Ok(format!("{name}({})", parts.join(", ")))
}

/// `__match_args__` に使うフィールド名のタプル。
fn match_args<'py>(py: Python<'py>, fields: &[&str]) -> PyResult<Bound<'py, PyTuple>> {
    PyTuple::new(py, fields)
}

/// 値の状態から求めた品質とフラグ。
#[pyclass(frozen, eq, hash, get_all, module = "afsdk_wrapper.core")]
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct StatusFlags {
    pub quality: Quality,
    pub substituted: bool,
    pub annotated: bool,
}

impl From<afsdk_core::StatusFlags> for StatusFlags {
    fn from(flags: afsdk_core::StatusFlags) -> Self {
        StatusFlags {
            quality: flags.quality.into(),
            substituted: flags.substituted,
            annotated: flags.annotated,
        }
    }
}

#[pymethods]
impl StatusFlags {
    #[new]
    fn py_new(quality: Quality, substituted: bool, annotated: bool) -> Self {
        StatusFlags {
            quality,
            substituted,
            annotated,
        }
    }

    #[classattr]
    fn __match_args__(py: Python<'_>) -> PyResult<Bound<'_, PyTuple>> {
        match_args(py, &["quality", "substituted", "annotated"])
    }

    fn __repr__(&self, py: Python<'_>) -> PyResult<String> {
        dataclass_repr(
            "StatusFlags",
            &[
                ("quality", self.quality.into_pyobject(py)?.into_any()),
                (
                    "substituted",
                    self.substituted.into_pyobject(py)?.to_owned().into_any(),
                ),
                (
                    "annotated",
                    self.annotated.into_pyobject(py)?.to_owned().into_any(),
                ),
            ],
        )
    }
}

/// デジタルステート（SYSTEM デジタルステートを含む）。
#[pyclass(frozen, eq, hash, get_all, module = "afsdk_wrapper.core")]
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct DigitalState {
    pub name: String,
    pub code: i64,
}

#[pymethods]
impl DigitalState {
    #[new]
    fn py_new(name: String, code: i64) -> Self {
        DigitalState { name, code }
    }

    #[classattr]
    fn __match_args__(py: Python<'_>) -> PyResult<Bound<'_, PyTuple>> {
        match_args(py, &["name", "code"])
    }

    fn __repr__(&self, py: Python<'_>) -> PyResult<String> {
        dataclass_repr(
            "DigitalState",
            &[
                ("name", self.name.as_str().into_pyobject(py)?.into_any()),
                ("code", self.code.into_pyobject(py)?.into_any()),
            ],
        )
    }
}

/// PI Point の情報。
#[pyclass(frozen, eq, hash, get_all, module = "afsdk_wrapper.core")]
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct PointInfo {
    pub name: String,
    pub point_type: PointType,
    pub step: bool,
}

#[pymethods]
impl PointInfo {
    #[new]
    fn py_new(name: String, point_type: PointType, step: bool) -> Self {
        PointInfo {
            name,
            point_type,
            step,
        }
    }

    #[classattr]
    fn __match_args__(py: Python<'_>) -> PyResult<Bound<'_, PyTuple>> {
        match_args(py, &["name", "point_type", "step"])
    }

    fn __repr__(&self, py: Python<'_>) -> PyResult<String> {
        dataclass_repr(
            "PointInfo",
            &[
                ("name", self.name.as_str().into_pyobject(py)?.into_any()),
                ("point_type", self.point_type.into_pyobject(py)?.into_any()),
                ("step", self.step.into_pyobject(py)?.to_owned().into_any()),
            ],
        )
    }
}

/// AF の要素の情報（`path` は完全なパス）。
#[pyclass(frozen, eq, hash, get_all, module = "afsdk_wrapper.core")]
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct ElementInfo {
    pub name: String,
    pub path: String,
    pub description: String,
    pub has_children: bool,
}

#[pymethods]
impl ElementInfo {
    #[new]
    fn py_new(name: String, path: String, description: String, has_children: bool) -> Self {
        ElementInfo {
            name,
            path,
            description,
            has_children,
        }
    }

    #[classattr]
    fn __match_args__(py: Python<'_>) -> PyResult<Bound<'_, PyTuple>> {
        match_args(py, &["name", "path", "description", "has_children"])
    }

    fn __repr__(&self, py: Python<'_>) -> PyResult<String> {
        dataclass_repr(
            "ElementInfo",
            &[
                ("name", self.name.as_str().into_pyobject(py)?.into_any()),
                ("path", self.path.as_str().into_pyobject(py)?.into_any()),
                (
                    "description",
                    self.description.as_str().into_pyobject(py)?.into_any(),
                ),
                (
                    "has_children",
                    self.has_children.into_pyobject(py)?.to_owned().into_any(),
                ),
            ],
        )
    }
}

/// AF の属性の情報（`pi_point` は PI Point データ参照のタグ名。なければ `None`）。
#[pyclass(frozen, eq, hash, get_all, module = "afsdk_wrapper.core")]
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct AttributeInfo {
    pub name: String,
    pub path: String,
    pub description: String,
    pub has_children: bool,
    pub pi_point: Option<String>,
}

#[pymethods]
impl AttributeInfo {
    #[new]
    fn py_new(
        name: String,
        path: String,
        description: String,
        has_children: bool,
        pi_point: Option<String>,
    ) -> Self {
        AttributeInfo {
            name,
            path,
            description,
            has_children,
            pi_point,
        }
    }

    #[classattr]
    fn __match_args__(py: Python<'_>) -> PyResult<Bound<'_, PyTuple>> {
        match_args(
            py,
            &["name", "path", "description", "has_children", "pi_point"],
        )
    }

    fn __repr__(&self, py: Python<'_>) -> PyResult<String> {
        dataclass_repr(
            "AttributeInfo",
            &[
                ("name", self.name.as_str().into_pyobject(py)?.into_any()),
                ("path", self.path.as_str().into_pyobject(py)?.into_any()),
                (
                    "description",
                    self.description.as_str().into_pyobject(py)?.into_any(),
                ),
                (
                    "has_children",
                    self.has_children.into_pyobject(py)?.to_owned().into_any(),
                ),
                ("pi_point", self.pi_point.as_deref().into_pyobject(py)?),
            ],
        )
    }
}

/// PI Point 単位の失敗。
#[pyclass(frozen, eq, hash, get_all, module = "afsdk_wrapper.core")]
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct PointError {
    pub point_name: String,
    pub kind: PointErrorKind,
    pub message: String,
}

impl From<afsdk_core::PointError> for PointError {
    fn from(error: afsdk_core::PointError) -> Self {
        PointError {
            point_name: error.point_name,
            kind: error.kind.into(),
            message: error.message,
        }
    }
}

#[pymethods]
impl PointError {
    #[new]
    fn py_new(point_name: String, kind: PointErrorKind, message: String) -> Self {
        PointError {
            point_name,
            kind,
            message,
        }
    }

    #[classattr]
    fn __match_args__(py: Python<'_>) -> PyResult<Bound<'_, PyTuple>> {
        match_args(py, &["point_name", "kind", "message"])
    }

    fn __repr__(&self, py: Python<'_>) -> PyResult<String> {
        dataclass_repr(
            "PointError",
            &[
                (
                    "point_name",
                    self.point_name.as_str().into_pyobject(py)?.into_any(),
                ),
                ("kind", self.kind.into_pyobject(py)?.into_any()),
                (
                    "message",
                    self.message.as_str().into_pyobject(py)?.into_any(),
                ),
            ],
        )
    }
}

/// データ型のクラスをモジュールに登録する。
pub fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<StatusFlags>()?;
    module.add_class::<DigitalState>()?;
    module.add_class::<PointInfo>()?;
    module.add_class::<ElementInfo>()?;
    module.add_class::<AttributeInfo>()?;
    module.add_class::<PointError>()?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn status_flags_and_point_error_convert_from_core() {
        let flags = afsdk_core::quality_from_status(64 | 24).expect("valid status");
        assert_eq!(
            StatusFlags::from(flags),
            StatusFlags {
                quality: Quality::QUESTIONABLE,
                substituted: true,
                annotated: false,
            }
        );
        let error = afsdk_core::PointError {
            point_name: "Missing".to_owned(),
            kind: afsdk_core::PointErrorKind::NotFound,
            message: "PI Point not found: Missing".to_owned(),
        };
        assert_eq!(PointError::from(error).kind, PointErrorKind::NOT_FOUND);
    }
}
