//! `PIValue` とそれを含む core のデータ型を Python に公開する PyO3 クラス。
//!
//! Python の `@dataclass(frozen=True)` と互換の使い方ができるようにする（`crates/afsdk-python/README.md`）。
//! - `PIValue` は時刻を UTC からのマイクロ秒、値を `afsdk_core::PIValueData` と同じ列挙で保持する
//!   （abi3 では PyO3 の datetime の API が使えないため、Python の `datetime` / `timedelta` を呼び出して変換する）
//! - 値を含む型（`PointValue`・`PointValues`・`PointSummaries`・`AttributeValue`）は、中身を Python の
//!   オブジェクトへの参照で保持する（取り出すたびに全件を作り直す複製を避け、同一性も保つため）
//! - `==` / `hash` は Python の規則（`1 == 1.0` など）に合わせるため、フィールドの Python のオブジェクトで比べる

use std::sync::OnceLock;

use pyo3::exceptions::{PyOverflowError, PyTypeError};
use pyo3::ffi;
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyBool, PyDict, PyFloat, PyInt, PyString, PyTuple};

use crate::enums::{Quality, SummaryType};
use crate::records::DigitalState;

/// Python の `datetime` モジュールの参照（UNIX エポック・`timedelta`・`timezone.utc`）。
///
/// 長さ 0 と 1 µs の `timedelta` も持ち、変換のたびに作らない。
struct DateTimeApi {
    datetime: Py<PyAny>,
    timedelta: Py<PyAny>,
    utc: Py<PyAny>,
    epoch: Py<PyAny>,
    zero: Py<PyAny>,
    microsecond: Py<PyAny>,
}

static DATETIME_API: PyOnceLock<DateTimeApi> = PyOnceLock::new();
static INVALID_ARGUMENT_ERROR: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
static MAPPING_ABC: PyOnceLock<Py<PyAny>> = PyOnceLock::new();

fn datetime_api(py: Python<'_>) -> PyResult<&DateTimeApi> {
    DATETIME_API.get_or_try_init(py, || {
        let module = py.import("datetime")?;
        let datetime = module.getattr("datetime")?;
        let utc = module.getattr("timezone")?.getattr("utc")?;
        let epoch = datetime.call1((1970, 1, 1, 0, 0, 0, 0, &utc))?;
        let timedelta = module.getattr("timedelta")?;
        Ok::<_, PyErr>(DateTimeApi {
            datetime: datetime.unbind(),
            zero: timedelta.call0()?.unbind(),
            microsecond: timedelta.call1((0, 0, 1))?.unbind(),
            timedelta: timedelta.unbind(),
            utc: utc.unbind(),
            epoch: epoch.unbind(),
        })
    })
}

/// core の `InvalidArgumentError`（Python で定義したドメイン例外）を作る。
pub(crate) fn invalid_argument(py: Python<'_>, message: &str) -> PyErr {
    let class = match INVALID_ARGUMENT_ERROR.get_or_try_init(py, || {
        py.import("afsdk_wrapper.core.errors")?
            .getattr("InvalidArgumentError")
            .map(Bound::unbind)
    }) {
        Ok(class) => class.bind(py),
        Err(error) => return error,
    };
    match class.call1((message,)) {
        Ok(error) => PyErr::from_value(error),
        Err(error) => error,
    }
}

/// `obj` が `collections.abc.Mapping` であることを検査する（非 `Mapping` は `TypeError`）。
pub(crate) fn check_is_mapping(obj: &Bound<'_, PyAny>) -> PyResult<()> {
    if obj.is_instance_of::<PyDict>() {
        return Ok(());
    }
    let py = obj.py();
    let mapping_abc = MAPPING_ABC.get_or_try_init(py, || {
        py.import("collections.abc")?
            .getattr("Mapping")
            .map(Bound::unbind)
    })?;
    if obj.is_instance(mapping_abc.bind(py))? {
        Ok(())
    } else {
        Err(PyTypeError::new_err(format!(
            "summaries must be a Mapping, not {}",
            obj.get_type().name()?
        )))
    }
}

/// 内部の `dict` を変更不能な `types.MappingProxyType` で包んだ読み取り専用ビューを作る。
pub(crate) fn mapping_proxy<'py>(
    py: Python<'py>,
    dict: &Bound<'py, PyDict>,
) -> PyResult<Bound<'py, PyAny>> {
    // SAFETY: `dict` は有効な `PyDict` であり、GIL 保持下で `PyDictProxy_New` は新しい所有参照を返す。
    unsafe { Bound::from_owned_ptr_or_err(py, ffi::PyDictProxy_New(dict.as_ptr())) }
}

/// `obj` が `cls`（またはそのサブクラス）のインスタンスか調べる（exact 一致を先に判定する）。
fn is_type_or_subclass(obj: &Bound<'_, PyAny>, cls: &Bound<'_, PyAny>) -> PyResult<bool> {
    if obj.get_type().is(cls) {
        return Ok(true);
    }
    obj.is_instance(cls)
}

/// タイムゾーン付きの UTC の `datetime` を、UNIX エポックからのマイクロ秒と UTC の `datetime` にする。
///
/// タイムゾーンが `timezone.utc` の場合（ほとんどの入力）は、オフセットの確認と作り直しを省く。
fn utc_timestamp<'py>(timestamp: &Bound<'py, PyAny>) -> PyResult<(i64, Bound<'py, PyAny>)> {
    let py = timestamp.py();
    let api = datetime_api(py)?;
    let exact = timestamp.get_type().is(api.datetime.bind(py));
    if !exact && !timestamp.is_instance(api.datetime.bind(py))? {
        return Err(PyTypeError::new_err("timestamp must be a datetime"));
    }
    let tzinfo = timestamp.getattr(intern!(py, "tzinfo"))?;
    if exact && tzinfo.is(api.utc.bind(py)) {
        return Ok((since_epoch_micros(api, timestamp)?, timestamp.clone()));
    }
    if tzinfo.is_none()
        || !timestamp
            .call_method0(intern!(py, "utcoffset"))?
            .eq(api.zero.bind(py))?
    {
        return Err(invalid_argument(
            py,
            "timestamp must be a timezone-aware UTC datetime",
        ));
    }
    let micros = since_epoch_micros(api, timestamp)?;
    Ok((micros, utc_datetime(py, micros)?))
}

/// タイムゾーン付きの `datetime` の UNIX エポックからのマイクロ秒。
fn since_epoch_micros(api: &DateTimeApi, timestamp: &Bound<'_, PyAny>) -> PyResult<i64> {
    let py = timestamp.py();
    delta_micros_i64(api, &timestamp.sub(api.epoch.bind(py))?)
}

/// `timedelta` の長さのマイクロ秒（`i64`、エポックからの日時差など範囲内が保証される経路向け）。
fn delta_micros_i64(api: &DateTimeApi, delta: &Bound<'_, PyAny>) -> PyResult<i64> {
    delta.floor_div(api.microsecond.bind(delta.py()))?.extract()
}

/// `timedelta` の長さのマイクロ秒（`i128`、`timedelta.min`〜`timedelta.max` 全域に対応）。
fn delta_micros_i128(api: &DateTimeApi, delta: &Bound<'_, PyAny>) -> PyResult<i128> {
    delta.floor_div(api.microsecond.bind(delta.py()))?.extract()
}

/// `timedelta` の長さをマイクロ秒（`i128`）で返す（`timedelta.min`〜`timedelta.max` 全域で桁あふれしない）。
pub(crate) fn timedelta_micros_i128(delta: &Bound<'_, PyAny>) -> PyResult<i128> {
    let py = delta.py();
    let api = datetime_api(py)?;
    if !is_type_or_subclass(delta, api.timedelta.bind(py))? {
        return Err(PyTypeError::new_err("interval must be a timedelta"));
    }
    delta_micros_i128(api, delta)
}

/// `timedelta` を厳密な `timedelta` オブジェクトとマイクロ秒（`i128`）の組にする。
pub(crate) fn exact_timedelta_and_micros_i128<'py>(
    delta: &Bound<'py, PyAny>,
) -> PyResult<(Bound<'py, PyAny>, i128)> {
    let py = delta.py();
    let api = datetime_api(py)?;
    let exact = delta.get_type().is(api.timedelta.bind(py));
    if !exact && !delta.is_instance(api.timedelta.bind(py))? {
        return Err(PyTypeError::new_err("interval must be a timedelta"));
    }
    let micros = delta_micros_i128(api, delta)?;
    if exact {
        Ok((delta.clone(), micros))
    } else {
        Ok((timedelta_from_micros_i128(py, micros)?, micros))
    }
}

/// マイクロ秒（`i128`）の長さを `timedelta` にする（`timedelta.min`〜`timedelta.max` 全域に対応）。
pub(crate) fn timedelta_from_micros_i128(
    py: Python<'_>,
    micros: i128,
) -> PyResult<Bound<'_, PyAny>> {
    const MICROS_PER_DAY: i128 = 86_400_000_000;
    let api = datetime_api(py)?;
    let days = micros.div_euclid(MICROS_PER_DAY);
    let rem_day = micros.rem_euclid(MICROS_PER_DAY);
    let seconds = rem_day / 1_000_000;
    let microseconds = rem_day % 1_000_000;
    api.timedelta.bind(py).call1((days, seconds, microseconds))
}

/// タイムゾーン付きの `datetime`（オフセットは任意）を UNIX エポックからのマイクロ秒にする。
///
/// Python 仕様に従い、`tzinfo is None` または `utcoffset() is None` は naive とみなして `InvalidArgumentError`。
pub(crate) fn aware_micros(timestamp: &Bound<'_, PyAny>) -> PyResult<i64> {
    let py = timestamp.py();
    let api = datetime_api(py)?;
    let exact = timestamp.get_type().is(api.datetime.bind(py));
    if !exact && !timestamp.is_instance(api.datetime.bind(py))? {
        return Err(PyTypeError::new_err("time must be a datetime"));
    }
    let tzinfo = timestamp.getattr(intern!(py, "tzinfo"))?;
    if !(exact && tzinfo.is(api.utc.bind(py)))
        && (tzinfo.is_none() || timestamp.call_method0(intern!(py, "utcoffset"))?.is_none())
    {
        return Err(invalid_argument(py, "datetime must be timezone-aware"));
    }
    since_epoch_micros(api, timestamp)
}

/// タイムゾーン付きの `datetime` を UTC の厳密な `datetime` オブジェクトとマイクロ秒の組にする。
///
/// UTC 換算で西暦 1〜9999 年を超えるオフセット付き `datetime` も `InvalidArgumentError` にする。
pub(crate) fn aware_utc_datetime_and_micros<'py>(
    timestamp: &Bound<'py, PyAny>,
) -> PyResult<(Bound<'py, PyAny>, i64)> {
    let py = timestamp.py();
    let api = datetime_api(py)?;
    let exact = timestamp.get_type().is(api.datetime.bind(py));
    if !exact && !timestamp.is_instance(api.datetime.bind(py))? {
        return Err(PyTypeError::new_err("time must be a datetime"));
    }
    let tzinfo = timestamp.getattr(intern!(py, "tzinfo"))?;
    let is_exact_utc = exact && tzinfo.is(api.utc.bind(py));
    if !is_exact_utc
        && (tzinfo.is_none() || timestamp.call_method0(intern!(py, "utcoffset"))?.is_none())
    {
        return Err(invalid_argument(py, "datetime must be timezone-aware"));
    }
    let micros = since_epoch_micros(api, timestamp)?;
    if is_exact_utc {
        Ok((timestamp.clone(), micros))
    } else {
        let dt = utc_datetime(py, micros).map_err(|err| {
            if err.is_instance_of::<PyOverflowError>(py) {
                invalid_argument(py, &format!("time out of range: {err}"))
            } else {
                err
            }
        })?;
        Ok((dt, micros))
    }
}

/// UNIX エポックからのマイクロ秒を UTC の `datetime` にする。
///
/// 暦の日時への分解は `afsdk_core`（`UtcTimestamp::to_civil`）で行い、`datetime(年, 月, 日, 時, 分, 秒,
/// マイクロ秒, timezone.utc)` を 1 回呼び出して作る（abi3 では PyO3 の `datetime` の API を使えないため）。
/// `datetime` の範囲外は `OverflowError`。
pub(crate) fn utc_datetime(py: Python<'_>, micros: i64) -> PyResult<Bound<'_, PyAny>> {
    let api = datetime_api(py)?;
    let civil = afsdk_core::UtcTimestamp::from_micros(micros)
        .to_civil()
        .map_err(|error| PyOverflowError::new_err(error.to_string()))?;
    api.datetime.bind(py).call1((
        civil.year,
        civil.month,
        civil.day,
        civil.hour,
        civil.minute,
        civil.second,
        civil.microsecond,
        api.utc.bind(py),
    ))
}

/// `PIValue.value` が取りうる値（`afsdk_core::PIValueData` と同じ構成）。
///
/// 頻出する数値型（`Float` / `Int` / `Bool`）で `PIValue` 全体のサイズを小さく保つため、
/// `String` と `DigitalState` は `Box` に収める。
#[derive(Debug, Clone, PartialEq)]
pub enum PIValueData {
    Float(f64),
    Int(i64),
    String(Box<str>),
    Bool(bool),
    DigitalState(Box<DigitalState>),
}

impl PIValueData {
    /// Python の値から変換する（最頻出の `float` 等は exact 判定を先に行い、サブクラスは `bool` を `int` より先に判定する）。
    pub(crate) fn extract(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        if value.is_exact_instance_of::<PyFloat>() {
            Ok(PIValueData::Float(value.extract()?))
        } else if value.is_exact_instance_of::<PyInt>() {
            Ok(PIValueData::Int(value.extract()?))
        } else if value.is_exact_instance_of::<PyString>() {
            Ok(PIValueData::String(
                value.extract::<String>()?.into_boxed_str(),
            ))
        } else if value.is_exact_instance_of::<PyBool>() {
            Ok(PIValueData::Bool(value.extract()?))
        } else if let Ok(state) = value.cast_exact::<DigitalState>() {
            Ok(PIValueData::DigitalState(Box::new(state.get().clone())))
        } else if value.is_instance_of::<PyBool>() {
            Ok(PIValueData::Bool(value.extract()?))
        } else if value.is_instance_of::<PyInt>() {
            Ok(PIValueData::Int(value.extract()?))
        } else if value.is_instance_of::<PyFloat>() {
            Ok(PIValueData::Float(value.extract()?))
        } else if value.is_instance_of::<PyString>() {
            Ok(PIValueData::String(
                value.extract::<String>()?.into_boxed_str(),
            ))
        } else if let Ok(state) = value.cast::<DigitalState>() {
            Ok(PIValueData::DigitalState(Box::new(state.get().clone())))
        } else {
            Err(PyTypeError::new_err(format!(
                "value must be float, int, str, bool or DigitalState, not {}",
                value.get_type().name()?
            )))
        }
    }

    /// Python の `==` 規則と等価な比較を Rust 側だけで行う（`1 == 1.0 == True` を含む）。
    fn py_eq(&self, other: &Self) -> bool {
        match (self, other) {
            (PIValueData::Float(a), PIValueData::Float(b)) => a == b,
            (PIValueData::Int(a), PIValueData::Int(b)) => a == b,
            (PIValueData::String(a), PIValueData::String(b)) => a == b,
            (PIValueData::Bool(a), PIValueData::Bool(b)) => a == b,
            (PIValueData::DigitalState(a), PIValueData::DigitalState(b)) => a == b,
            (PIValueData::Bool(b), PIValueData::Int(i))
            | (PIValueData::Int(i), PIValueData::Bool(b)) => i64::from(*b) == *i,
            (PIValueData::Bool(b), PIValueData::Float(f))
            | (PIValueData::Float(f), PIValueData::Bool(b)) => f64::from(u8::from(*b)) == *f,
            (PIValueData::Int(i), PIValueData::Float(f))
            | (PIValueData::Float(f), PIValueData::Int(i)) => int_eq_float(*i, *f),
            _ => false,
        }
    }

    fn to_object<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        Ok(match self {
            PIValueData::Float(value) => value.into_pyobject(py)?.into_any(),
            PIValueData::Int(value) => value.into_pyobject(py)?.into_any(),
            PIValueData::String(value) => value.as_ref().into_pyobject(py)?.into_any(),
            PIValueData::Bool(value) => value.into_pyobject(py)?.to_owned().into_any(),
            PIValueData::DigitalState(state) => Bound::new(py, (**state).clone())?.into_any(),
        })
    }
}

/// Python の `int == float` と厳密に等価な比較（53bit を超える `i64` でも丸め誤差を出さない）。
fn int_eq_float(i: i64, f: f64) -> bool {
    const LIMIT: f64 = 9_223_372_036_854_775_808.0; // 2^63
    if !f.is_finite() || f.fract() != 0.0 || !(-LIMIT..LIMIT).contains(&f) {
        return false;
    }
    #[allow(clippy::cast_possible_truncation)]
    let as_i64 = f as i64;
    as_i64 == i
}

/// `Name(field=repr(value), ...)` 形式の repr を作る。
fn dataclass_repr(name: &str, fields: &[(&str, Bound<'_, PyAny>)]) -> PyResult<String> {
    let parts = fields
        .iter()
        .map(|(field, value)| Ok(format!("{field}={}", value.repr()?)))
        .collect::<PyResult<Vec<_>>>()?;
    Ok(format!("{name}({})", parts.join(", ")))
}

/// 時系列の 1 値。`timestamp` はタイムゾーン付きの UTC。
///
/// AF SDK の値から作る場合（`from_parts`）は、時刻の `datetime` を最初に参照したときに作って保持する
/// （`timestamp` を参照しない処理で `datetime` を作らないため）。範囲は作るときに検査済み。
#[pyclass(frozen, module = "afsdk_wrapper.core")]
pub struct PIValue {
    micros: i64,
    timestamp: OnceLock<Py<PyAny>>,
    value: PIValueData,
    quality: Quality,
    substituted: bool,
    annotated: bool,
}

impl PIValue {
    /// 時刻の `datetime`（未作成なら作って保持する）。
    ///
    /// 作る処理は Python を呼び出すため、ロックの中では作らない（`OnceLock::get_or_init` の中で
    /// GIL が切り替わるとデッドロックしうるため）。同時に作られた場合は先に保持した方を使う。
    fn timestamp_object<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        if let Some(timestamp) = self.timestamp.get() {
            return Ok(timestamp.bind(py).clone());
        }
        let created = utc_datetime(py, self.micros)?;
        Ok(match self.timestamp.set(created.clone().unbind()) {
            Ok(()) => created,
            Err(_) => self
                .timestamp
                .get()
                .map_or(created, |timestamp| timestamp.bind(py).clone()),
        })
    }

    fn fields<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyTuple>> {
        PyTuple::new(
            py,
            [
                self.timestamp_object(py)?,
                self.value.to_object(py)?,
                self.quality.into_pyobject(py)?.into_any(),
                self.substituted.into_pyobject(py)?.to_owned().into_any(),
                self.annotated.into_pyobject(py)?.to_owned().into_any(),
            ],
        )
    }
}

impl PIValue {
    /// マイクロ秒・値・状態のフラグから作る。時刻が `datetime` の範囲外なら `OverflowError`
    /// （`datetime` は最初に参照したときに作るため、ここでは暦分解せず範囲だけを検査する）。
    pub(crate) fn from_parts(
        micros: i64,
        value: PIValueData,
        flags: afsdk_core::StatusFlags,
    ) -> PyResult<Self> {
        afsdk_core::UtcTimestamp::from_micros(micros)
            .check_civil_range()
            .map_err(|error| PyOverflowError::new_err(error.to_string()))?;
        Ok(PIValue {
            micros,
            timestamp: OnceLock::new(),
            value,
            quality: flags.quality.into(),
            substituted: flags.substituted,
            annotated: flags.annotated,
        })
    }
}

#[pymethods]
impl PIValue {
    #[new]
    #[pyo3(signature = (timestamp, value, quality = Quality::GOOD, substituted = false, annotated = false))]
    fn py_new(
        timestamp: &Bound<'_, PyAny>,
        value: &Bound<'_, PyAny>,
        quality: Quality,
        substituted: bool,
        annotated: bool,
    ) -> PyResult<Self> {
        let (micros, normalized) = utc_timestamp(timestamp)?;
        Ok(PIValue {
            micros,
            timestamp: OnceLock::from(normalized.unbind()),
            value: PIValueData::extract(value)?,
            quality,
            substituted,
            annotated,
        })
    }

    #[getter]
    fn timestamp<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        self.timestamp_object(py)
    }

    #[getter]
    fn value<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        self.value.to_object(py)
    }

    #[getter]
    fn quality(&self) -> Quality {
        self.quality
    }

    #[getter]
    fn substituted(&self) -> bool {
        self.substituted
    }

    #[getter]
    fn annotated(&self) -> bool {
        self.annotated
    }

    #[classattr]
    fn __match_args__(py: Python<'_>) -> PyResult<Bound<'_, PyTuple>> {
        PyTuple::new(
            py,
            ["timestamp", "value", "quality", "substituted", "annotated"],
        )
    }

    fn __eq__(&self, other: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        let py = other.py();
        match other.cast::<PIValue>() {
            Ok(other) => {
                let rhs = other.get();
                // マイクロ秒・品質・フラグ・値を Rust 側で直接比較し、datetime やタプルを作らない
                let equal = self.micros == rhs.micros
                    && self.quality == rhs.quality
                    && self.substituted == rhs.substituted
                    && self.annotated == rhs.annotated
                    && self.value.py_eq(&rhs.value);
                Ok(equal.into_pyobject(py)?.to_owned().into_any().unbind())
            }
            Err(_) => Ok(py.NotImplemented()),
        }
    }

    fn __hash__(&self, py: Python<'_>) -> PyResult<isize> {
        let value_obj = match &self.value {
            // CPython 3.10+ は NaN のハッシュを PyFloat のポインタで計算するため、
            // 毎回一時 PyFloat を作ると hash(v) が変動し `v in {v}` が破綻する。
            // NaN のときは不変の PIValue 自身のアドレスから安定したハッシュを計算する。
            PIValueData::Float(v) if v.is_nan() => (std::ptr::from_ref(self) as usize)
                .into_pyobject(py)?
                .into_any(),
            other => other.to_object(py)?,
        };
        PyTuple::new(
            py,
            [
                self.timestamp_object(py)?,
                value_obj,
                self.quality.into_pyobject(py)?.into_any(),
                self.substituted.into_pyobject(py)?.to_owned().into_any(),
                self.annotated.into_pyobject(py)?.to_owned().into_any(),
            ],
        )?
        .hash()
    }

    fn __repr__(&self, py: Python<'_>) -> PyResult<String> {
        let fields = self.fields(py)?;
        let names = ["timestamp", "value", "quality", "substituted", "annotated"];
        let pairs = names
            .iter()
            .zip(fields.iter())
            .map(|(name, value)| (*name, value))
            .collect::<Vec<_>>();
        dataclass_repr("PIValue", &pairs)
    }
}

/// フィールドの Python のオブジェクトのタプルで `==` / `hash` / repr を実装する値の型を定義する。
macro_rules! py_value_record {
    (
        $name:ident { $($field:ident),+ $(,)? }
        $($constructor:item)*
    ) => {
        #[pymethods]
        impl $name {
            $($constructor)*

            #[classattr]
            fn __match_args__(py: Python<'_>) -> PyResult<Bound<'_, PyTuple>> {
                PyTuple::new(py, [$(stringify!($field)),+])
            }

            fn __eq__(&self, other: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
                let py = other.py();
                match other.cast::<$name>() {
                    Ok(other) => {
                        let equal = self.eq_fields(py, other.get())?;
                        Ok(equal.into_pyobject(py)?.to_owned().into_any().unbind())
                    }
                    Err(_) => Ok(py.NotImplemented()),
                }
            }

            fn __hash__(&self, py: Python<'_>) -> PyResult<isize> {
                self.fields(py)?.hash()
            }

            fn __repr__(&self, py: Python<'_>) -> PyResult<String> {
                let fields = self.fields(py)?;
                let names = [$(stringify!($field)),+];
                let pairs = names
                    .iter()
                    .zip(fields.iter())
                    .map(|(name, value)| (*name, value))
                    .collect::<Vec<_>>();
                dataclass_repr(stringify!($name), &pairs)
            }
        }
    };
}

/// 1 つの PI Point の単一値。
#[pyclass(frozen, get_all, module = "afsdk_wrapper.core")]
pub struct PointValue {
    point_name: Py<PyString>,
    value: Py<PIValue>,
}

impl PointValue {
    pub(crate) fn point_name_py(&self) -> &Py<PyString> {
        &self.point_name
    }

    fn eq_fields(&self, py: Python<'_>, other: &Self) -> PyResult<bool> {
        Ok(self
            .point_name
            .bind(py)
            .as_any()
            .eq(other.point_name.bind(py))?
            && self.value.bind(py).as_any().eq(other.value.bind(py))?)
    }

    fn fields<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyTuple>> {
        PyTuple::new(
            py,
            [
                self.point_name.bind(py).clone().into_any(),
                self.value.bind(py).clone().into_any(),
            ],
        )
    }
}

py_value_record! {
    PointValue { point_name, value }

    #[new]
    fn py_new(point_name: Bound<'_, PyString>, value: Bound<'_, PIValue>) -> Self {
        PointValue {
            point_name: point_name.unbind(),
            value: value.unbind(),
        }
    }
}

/// 要素がすべて `PIValue` のタプルにする（タプル以外の列も受け付け、タプルに変換する）。
pub(crate) fn pi_value_tuple<'py>(values: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyTuple>> {
    let tuple = match values.cast::<PyTuple>() {
        Ok(tuple) => tuple.clone(),
        Err(_) => PyTuple::new(
            values.py(),
            values.try_iter()?.collect::<PyResult<Vec<_>>>()?,
        )?,
    };
    for item in tuple.iter() {
        if item.cast::<PIValue>().is_err() {
            return Err(PyTypeError::new_err(format!(
                "values must be PIValue, not {}",
                item.get_type().name()?
            )));
        }
    }
    Ok(tuple)
}

/// 1 つの PI Point の値の列。
#[pyclass(frozen, get_all, module = "afsdk_wrapper.core")]
pub struct PointValues {
    point_name: Py<PyString>,
    values: Py<PyTuple>,
}

impl PointValues {
    pub(crate) fn point_name_py(&self) -> &Py<PyString> {
        &self.point_name
    }

    /// すべての要素が `PIValue` と保証されたタプルから直接作る（再検証を省く）。
    pub(crate) fn from_checked_tuple(
        point_name: Bound<'_, PyString>,
        values: Bound<'_, PyTuple>,
    ) -> Self {
        PointValues {
            point_name: point_name.unbind(),
            values: values.unbind(),
        }
    }

    fn eq_fields(&self, py: Python<'_>, other: &Self) -> PyResult<bool> {
        Ok(self
            .point_name
            .bind(py)
            .as_any()
            .eq(other.point_name.bind(py))?
            && self.values.bind(py).as_any().eq(other.values.bind(py))?)
    }

    fn fields<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyTuple>> {
        PyTuple::new(
            py,
            [
                self.point_name.bind(py).clone().into_any(),
                self.values.bind(py).clone().into_any(),
            ],
        )
    }
}

py_value_record! {
    PointValues { point_name, values }

    #[new]
    fn py_new(point_name: Bound<'_, PyString>, values: &Bound<'_, PyAny>) -> PyResult<Self> {
        Ok(PointValues {
            point_name: point_name.unbind(),
            values: pi_value_tuple(values)?.unbind(),
        })
    }
}

/// 1 つの PI Point のサマリー。`summaries` は種別ごとの値の列（読み取り専用 `MappingProxyType`）。
#[pyclass(frozen, module = "afsdk_wrapper.core")]
pub struct PointSummaries {
    point_name: Py<PyString>,
    summaries: Py<PyDict>,
    summaries_view: Py<PyAny>,
}

impl PointSummaries {
    pub(crate) fn point_name_py(&self) -> &Py<PyString> {
        &self.point_name
    }

    /// 検証済みの内部 `PyDict` から直接作る（再検証を省く）。
    pub(crate) fn from_checked_dict(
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

fn validate_summary_entry(key: &Bound<'_, PyAny>, values: &Bound<'_, PyAny>) -> PyResult<()> {
    if key.cast::<SummaryType>().is_err() {
        return Err(PyTypeError::new_err("summaries keys must be SummaryType"));
    }
    if values.cast::<PyTuple>().is_err() {
        return Err(PyTypeError::new_err(
            "summaries values must be tuples of PIValue",
        ));
    }
    pi_value_tuple(values)?;
    Ok(())
}

#[pymethods]
impl PointSummaries {
    #[new]
    fn py_new(point_name: Bound<'_, PyString>, summaries: &Bound<'_, PyAny>) -> PyResult<Self> {
        let py = summaries.py();
        check_is_mapping(summaries)?;
        let copied = PyDict::new(py);
        if let Ok(dict) = summaries.cast::<PyDict>() {
            for (key, values) in dict.iter() {
                validate_summary_entry(&key, &values)?;
                copied.set_item(key, values)?;
            }
        } else {
            for item in summaries.call_method0(intern!(py, "items"))?.try_iter()? {
                let (key, values): (Bound<'_, PyAny>, Bound<'_, PyAny>) = item?.extract()?;
                validate_summary_entry(&key, &values)?;
                copied.set_item(key, values)?;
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
        match other.cast::<PointSummaries>() {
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
            "PointSummaries(point_name={}, summaries={})",
            self.point_name.bind(py).repr()?,
            self.summaries.bind(py).repr()?
        ))
    }
}

/// AF の属性の値。値が null の属性では `value` が `None`。
#[pyclass(frozen, get_all, module = "afsdk_wrapper.core")]
pub struct AttributeValue {
    attribute_path: Py<PyString>,
    value: Option<Py<PIValue>>,
}

impl AttributeValue {
    fn eq_fields(&self, py: Python<'_>, other: &Self) -> PyResult<bool> {
        if !self
            .attribute_path
            .bind(py)
            .as_any()
            .eq(other.attribute_path.bind(py))?
        {
            return Ok(false);
        }
        match (&self.value, &other.value) {
            (Some(a), Some(b)) => a.bind(py).as_any().eq(b.bind(py)),
            (None, None) => Ok(true),
            _ => Ok(false),
        }
    }

    fn fields<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyTuple>> {
        let value = match &self.value {
            Some(value) => value.bind(py).clone().into_any(),
            None => py.None().into_bound(py),
        };
        PyTuple::new(py, [self.attribute_path.bind(py).clone().into_any(), value])
    }
}

py_value_record! {
    AttributeValue { attribute_path, value }

    #[new]
    fn py_new(attribute_path: Bound<'_, PyString>, value: Option<Bound<'_, PIValue>>) -> Self {
        AttributeValue {
            attribute_path: attribute_path.unbind(),
            value: value.map(Bound::unbind),
        }
    }
}

/// 値の型のクラスをモジュールに登録する。
pub fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<PIValue>()?;
    module.add_class::<PointValue>()?;
    module.add_class::<PointValues>()?;
    module.add_class::<PointSummaries>()?;
    module.add_class::<AttributeValue>()?;
    Ok(())
}
